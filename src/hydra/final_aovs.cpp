/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "hydra/final_aovs.h"
#include "hydra/session.h"

#include "scene/background.h"
#include "scene/film.h"
#include "scene/integrator.h"
#include "scene/object.h"
#include "scene/pass.h"
#include "scene/scene.h"
#include "scene/shader.h"
#include "util/color.h"
#include "util/colorspace.h"
#include "util/murmurhash.h"
#include "util/string.h"
#include "util/transform.h"

#include <pxr/base/arch/export.h>
#include <pxr/base/tf/diagnostic.h>
#include <pxr/base/tf/stringUtils.h>

#include <OpenImageIO/imageio.h>

#include <algorithm>
#include <cstring>
#include <mutex>
#include <set>

HDCYCLES_NAMESPACE_OPEN_SCOPE

namespace {

/* Names of the host's list: every light group of the scene, and the beauty before denoising. */
const std::string kLightgroups = "lightgroups";
const std::string kNoisyBeauty = "combined_noisy";
const std::string kBeauty = "combined";

std::mutex hostMutex;
std::string hostNames;
unsigned int hostVersion = 0;

std::vector<std::string> HostNames(const unsigned int version)
{
  const std::lock_guard<std::mutex> lock(hostMutex);
  if (version == 0 || version != hostVersion) {
    return {};
  }
  return TfStringTokenize(hostNames);
}

/* The host's names with "lightgroups" replaced by "lightgroup:<name>" for each light group of the
 * objects, lights and world, once each, in the host's order. */
std::vector<std::string> ExpandNames(Scene *scene, const unsigned int version)
{
  std::vector<std::string> names;
  const auto add = [&names](const std::string &name) {
    if (std::find(names.begin(), names.end(), name) == names.end()) {
      names.push_back(name);
    }
  };
  for (const std::string &name : HostNames(version)) {
    if (name != kLightgroups) {
      add(name);
      continue;
    }
    std::set<std::string> lightgroups;
    for (const Object *object : scene->objects) {
      if (!object->get_lightgroup().empty()) {
        lightgroups.insert(object->get_lightgroup().string());
      }
    }
    if (!scene->background->get_lightgroup().empty()) {
      lightgroups.insert(scene->background->get_lightgroup().string());
    }
    for (const std::string &lightgroup : lightgroups) {
      add("lightgroup:" + lightgroup);
    }
  }
  return names;
}

struct Layer {
  /* The host's name, and the pass and its channel count. */
  std::string name;
  std::string pass;
  int channels = 0;
  PassType type = PASS_NONE;
  /* Rows bottom up, like the Cycles film. */
  std::vector<float> pixels;
};

/* The final AOVs of the last final render. Kept after the render pass syncs without them again
 * (the viewport after a final render), until the next final render. */
struct Store {
  std::mutex mutex;
  /* The session whose tiles go here, none once it synced without final AOVs. */
  const HdCyclesSession *owner = nullptr;
  int width = 0;
  int height = 0;
  std::vector<Layer> layers;
  std::vector<std::pair<std::string, std::string>> metadata;
} store;

/* Cryptomatte metadata of the specification (like the render stats husk writes). */
void AddCryptomatteMetadata(Scene *scene, std::vector<std::pair<std::string, std::string>> &out)
{
  const int cryptomatte = scene->film->get_cryptomatte_passes();
  const auto addLayer = [&](const std::string &name, const std::string &manifest) {
    const uint32_t hash = util_murmur_hash3(name.c_str(), name.length(), 0);
    const std::string prefix = string_printf("cryptomatte/%08x", hash).substr(0, 19) + "/";
    out.emplace_back(prefix + "name", name);
    out.emplace_back(prefix + "hash", "MurmurHash3_32");
    out.emplace_back(prefix + "conversion", "uint32_to_float32");
    out.emplace_back(prefix + "manifest", manifest);
  };
  if (cryptomatte & CRYPT_OBJECT) {
    addLayer("CryptoObject", scene->object_manager->get_cryptomatte_objects(scene));
  }
  if (cryptomatte & CRYPT_MATERIAL) {
    addLayer("CryptoMaterial", scene->shader_manager->get_cryptomatte_materials(scene));
  }
  if (cryptomatte & CRYPT_ASSET) {
    addLayer("CryptoAsset", scene->object_manager->get_cryptomatte_assets(scene));
  }
}

/* Channel names: the beauty unprefixed (RGBA), color passes RGB(A), vectors XYZ(W), UVs UVW,
 * depths Z, other values X. */
std::vector<std::string> ChannelNames(const Layer &layer, const bool prefixed)
{
  const char *suffixes = "RGBA";
  switch (layer.type) {
    case PASS_NORMAL:
    case PASS_POSITION:
    case PASS_MOTION:
    case PASS_DENOISING_NORMAL:
      suffixes = "XYZW";
      break;
    case PASS_UV:
      suffixes = "UVW";
      break;
    case PASS_DEPTH:
    case PASS_MIST:
    case PASS_DENOISING_DEPTH:
      suffixes = "Z";
      break;
    default:
      if (layer.channels == 1) {
        suffixes = "X";
      }
      break;
  }
  std::string prefix;
  if (prefixed && layer.name != kBeauty) {
    prefix = TfStringReplace(layer.name, ":", "_") + ".";
  }
  std::vector<std::string> names;
  for (int c = 0; c < layer.channels; ++c) {
    names.push_back(prefix + (c < int(strlen(suffixes)) ? std::string(1, suffixes[c]) :
                                                          std::to_string(c)));
  }
  return names;
}

/* Passes that keep full floats in half float files: IDs, hashes, distances and positions. */
bool NeedsFullFloat(const PassType type)
{
  return type == PASS_CRYPTOMATTE || type == PASS_DEPTH || type == PASS_POSITION ||
         type == PASS_OBJECT_ID || type == PASS_MATERIAL_ID || type == PASS_UV ||
         type == PASS_DENOISING_DEPTH;
}

/* Writes interleaved float pixels, rows bottom up. */
bool WritePixels(const std::string &path,
                 const OIIO::ImageSpec &spec,
                 const std::vector<float> &pixels)
{
  auto out = OIIO::ImageOutput::create(path);
  if (!out || !out->open(path, spec)) {
    TF_RUNTIME_ERROR("Cycles: cannot write %s: %s", path.c_str(), OIIO::geterror().c_str());
    return false;
  }
  /* Files are top down: start at the last row with a negative row stride. */
  const OIIO::stride_t rowBytes = OIIO::stride_t(spec.width) * spec.nchannels * sizeof(float);
  const bool written = out->write_image(OIIO::TypeDesc::FLOAT,
                                        pixels.data() + size_t(spec.height - 1) *
                                                            spec.width * spec.nchannels,
                                        OIIO::AutoStride,
                                        -rowBytes);
  if (!written || !out->close()) {
    TF_RUNTIME_ERROR("Cycles: cannot write %s: %s", path.c_str(), out->geterror().c_str());
    return false;
  }
  return true;
}

bool WriteExr(const std::string &path,
              const std::vector<const Layer *> &layers,
              const bool prefixed,
              const bool half,
              const std::string &compression)
{
  std::vector<std::string> channelNames;
  std::vector<OIIO::TypeDesc> formats;
  for (const Layer *layer : layers) {
    for (const std::string &name : ChannelNames(*layer, prefixed)) {
      channelNames.push_back(name);
      formats.push_back(half && !NeedsFullFloat(layer->type) ? OIIO::TypeDesc::HALF :
                                                               OIIO::TypeDesc::FLOAT);
    }
  }
  const int width = store.width;
  const int height = store.height;
  const size_t channels = channelNames.size();
  OIIO::ImageSpec spec(width, height, int(channels), OIIO::TypeDesc::FLOAT);
  spec.channelnames = channelNames;
  if (half) {
    spec.channelformats = formats;
  }
  spec.attribute("compression", compression.empty() ? std::string("zip") : compression);
  for (const auto &[key, value] : store.metadata) {
    spec.attribute(key, value);
  }

  /* Interleaved, rows bottom up.
   * shortcut: a second copy of the frame; write the layers by channel ranges (OIIO write_image
   * chbegin/chend) if the memory of big frames matters. */
  std::vector<float> pixels(size_t(width) * height * channels);
  size_t first = 0;
  for (const Layer *layer : layers) {
    for (size_t i = 0; i < size_t(width) * height; ++i) {
      std::copy_n(&layer->pixels[i * layer->channels], layer->channels, &pixels[i * channels + first]);
    }
    first += layer->channels;
  }

  return WritePixels(path, spec, pixels);
}

/* Passes of numbers, not colors: integer textures hold them as they are, not sRGB encoded. */
bool IsDataPass(const PassType type)
{
  return NeedsFullFloat(type) || type == PASS_NORMAL || type == PASS_ROUGHNESS ||
         type == PASS_AO || type == PASS_MIST || type == PASS_MOTION ||
         type == PASS_DENOISING_NORMAL;
}

/* A layer as a texture: RGB, or Y for one channel. OpenEXR linear, in half or full floats, other
 * formats in 16 or 8 bits, colors sRGB encoded, with Rec.709 primaries whatever scene linear is.
 * Signed normals are mapped from -1..1 to 0..1. */
bool WriteTexture(const std::string &path,
                  const Layer &layer,
                  const bool bits16,
                  const bool signedNormals)
{
  const bool exr = TfStringEndsWith(TfStringToLower(path), ".exr");
  const int channels = std::min(layer.channels, 3);
  const bool srgb = !exr && !IsDataPass(layer.type);
  const bool map = signedNormals && layer.type == PASS_NORMAL;
  std::vector<float> pixels(size_t(store.width) * store.height * channels);
  for (size_t i = 0; i < pixels.size(); ++i) {
    const float value = layer.pixels[i / channels * layer.channels + i % channels];
    pixels[i] = map ? value * 0.5f + 0.5f : value;
  }
  if (srgb) {
    if (channels == 3 &&
        strcmp(ColorSpaceManager::get_scene_linear_interop_id(), "lin_rec709_scene") != 0)
    {
      const Transform toRec709 = ColorSpaceManager::get_xyz_to_rec709() *
                                 transform_inverse(
                                     ColorSpaceManager::get_xyz_to_scene_linear_rgb());
      for (size_t i = 0; i < pixels.size(); i += 3) {
        const float3 color = transform_direction(
            &toRec709, make_float3(pixels[i], pixels[i + 1], pixels[i + 2]));
        pixels[i] = color.x;
        pixels[i + 1] = color.y;
        pixels[i + 2] = color.z;
      }
    }
    for (float &value : pixels) {
      value = color_linear_to_srgb(value);
    }
  }
  OIIO::ImageSpec spec(store.width,
                       store.height,
                       channels,
                       exr ? (bits16 ? OIIO::TypeDesc::HALF : OIIO::TypeDesc::FLOAT) :
                             (bits16 ? OIIO::TypeDesc::UINT16 : OIIO::TypeDesc::UINT8));
  spec.channelnames = channels == 1 ? std::vector<std::string>{"Y"} :
                                      std::vector<std::string>{"R", "G", "B"};
  spec.channelnames.resize(channels);
  if (exr) {
    spec.attribute("compression", "zip");
  }
  else {
    spec.attribute("oiio:ColorSpace", srgb ? "sRGB" : "Raw");
  }
  return WritePixels(path, spec, pixels);
}

}  // namespace

unsigned int FinalAovsVersion()
{
  const std::lock_guard<std::mutex> lock(hostMutex);
  return hostNames.find_first_not_of(" \t") == std::string::npos ? 0 : hostVersion;
}

HdRenderPassAovBindingVector AddFinalAovBindings(const HdRenderPassAovBindingVector &aovBindings,
                                                 Scene *scene,
                                                 const unsigned int version)
{
  HdRenderPassAovBindingVector result = aovBindings;
  for (const std::string &name : ExpandNames(scene, version)) {
    if (name != kNoisyBeauty) {
      HdRenderPassAovBinding binding;
      binding.aovName = TfToken(name);
      result.push_back(binding);
    }
  }
  return result;
}

void FinishFinalAovs(
    const HdCyclesSession *session,
    Scene *scene,
    const unsigned int version)
{
  const std::lock_guard<std::mutex> lock(store.mutex);
  if (version == 0) {
    /* Keep the last final render's AOVs for the host to write. */
    if (store.owner == session) {
      store.owner = nullptr;
    }
    return;
  }
  store.owner = session;
  store.layers.clear();
  store.metadata.clear();
  store.width = store.height = 0;

  const auto findPass = [scene](const std::string &name) -> const Pass * {
    for (const Pass *pass : scene->passes) {
      if (pass->get_name() == name) {
        return pass;
      }
    }
    return nullptr;
  };
  const auto passName = [session](const std::string &name) {
    const std::string &pass = session->GetAovSource(TfToken(name)).pass;
    return pass.empty() ? name : pass;
  };

  for (const std::string &name : ExpandNames(scene, version)) {
    Layer layer;
    layer.name = name;
    layer.pass = passName(name);
    if (name == kNoisyBeauty) {
      /* The beauty itself without denoising. */
      layer.pass = passName(kBeauty);
      if (scene->integrator->get_use_denoise()) {
        Pass *pass = scene->create_node<Pass>();
        pass->set_type(PASS_COMBINED);
        pass->set_mode(PassMode::NOISY);
        pass->set_name(ustring(kNoisyBeauty));
        layer.pass = kNoisyBeauty;
      }
      layer.type = PASS_COMBINED;
      layer.channels = 4;
    }
    else if (const Pass *pass = findPass(layer.pass)) {
      layer.type = pass->get_type();
      layer.channels = pass->get_info().num_components;
    }
    if (layer.channels <= 0) {
      TF_WARN("Cycles: no pass for the final AOV %s", name.c_str());
      continue;
    }
    store.layers.push_back(std::move(layer));
  }
  AddCryptomatteMetadata(scene, store.metadata);
}

void StoreFinalAovs(const HdCyclesSession *session,
                    const OutputDriver::Tile &tile,
                    const std::function<void(const std::string &, float *, size_t)> &convert)
{
  const std::lock_guard<std::mutex> lock(store.mutex);
  if (store.owner != session || store.layers.empty()) {
    return;
  }
  store.width = tile.full_size.x;
  store.height = tile.full_size.y;
  for (Layer &layer : store.layers) {
    /* A new size, or freed by the last HdCyclesWriteFinalAovs */
    const size_t size = size_t(store.width) * store.height * layer.channels;
    if (layer.pixels.size() != size) {
      layer.pixels.assign(size, 0.0f);
    }
  }
  if (tile.offset.x < 0 || tile.offset.y < 0 || tile.offset.x + tile.size.x > store.width ||
      tile.offset.y + tile.size.y > store.height)
  {
    return;
  }
  std::vector<float> pixels;
  for (Layer &layer : store.layers) {
    pixels.resize(size_t(tile.size.x) * tile.size.y * layer.channels);
    if (!tile.get_pass_pixels(layer.pass, layer.channels, pixels.data())) {
      continue;
    }
    if (layer.type != PASS_CRYPTOMATTE && layer.type != PASS_OBJECT_ID &&
        layer.type != PASS_MATERIAL_ID)
    {
      convert(layer.name, pixels.data(), layer.channels);
    }
    const size_t rowFloats = size_t(tile.size.x) * layer.channels;
    for (int y = 0; y < tile.size.y; ++y) {
      std::copy_n(&pixels[y * rowFloats],
                  rowFloats,
                  &layer.pixels[(size_t(tile.offset.y + y) * store.width + tile.offset.x) *
                                layer.channels]);
    }
  }
}

HDCYCLES_NAMESPACE_CLOSE_SCOPE

/* The passes final frames render besides the Hydra AOV bindings, for hosts that bind only the
 * color and depth AOVs (Maya): render var source names separated by spaces, e.g. "combined
 * diffuse_direct normal depth CryptoObject00 lightgroups". Cycles pass names, Cryptomatte layers,
 * "lightgroup:<name>", "lightgroups" (every light group of the scene), "combined_noisy" (the
 * beauty before denoising), shader AOV names. They apply to render passes drawn while a render
 * callback is set (HdCyclesSetRenderCallback); nullptr or "" for none. Every call renders them
 * again with the scene of the next final frame. */
extern "C" ARCH_EXPORT void HdCyclesSetFinalAovs(const char *names)
{
  const std::lock_guard<std::mutex> lock(HD_CYCLES_NS::hostMutex);
  HD_CYCLES_NS::hostNames = names ? names : "";
  ++HD_CYCLES_NS::hostVersion;
}

/* Writes the final AOVs of the last final frame to OpenEXR: all in one multi-layer file (the
 * beauty as RGBA, the others as "<name>.R" ...), or with "<RenderPass>" in the path one file per
 * AOV, the token replaced by its name (':' as '_'). flags: 1 half floats (but IDs, Cryptomatte,
 * depth, position, UV), 2 skip the beauty ("combined"), 4 textures (with "<RenderPass>"): RGB
 * files of the format of the path's extension, 16 bits per channel with flag 1, else 8 (OpenEXR
 * 32), colors sRGB encoded but in OpenEXR, 8 with 4: the normals are -1..1 (baked in object or
 * world space), written as 0..1. compression: OpenEXR compression ("zip", "piz",
 * "dwaa", "none", ...). Returns the number of AOVs written, -1 on errors. */
extern "C" ARCH_EXPORT int HdCyclesWriteFinalAovs(const char *path,
                                                  const int flags,
                                                  const char *compression)
{
  using namespace HD_CYCLES_NS;
  const std::lock_guard<std::mutex> lock(store.mutex);
  if (!path || store.width <= 0 || store.height <= 0) {
    return store.layers.empty() ? 0 : -1;
  }
  std::vector<const Layer *> layers;
  for (const Layer &layer : store.layers) {
    if (!((flags & 2) && layer.name == kBeauty) && !layer.pixels.empty()) {
      layers.push_back(&layer);
    }
  }
  const bool half = flags & 1;
  const std::string comp = compression ? compression : "";
  const std::string file = path;
  static const std::string token = "<RenderPass>";
  bool ok = true;
  if (file.find(token) == std::string::npos) {
    ok = layers.empty() || WriteExr(file, layers, true, half, comp);
  }
  else {
    for (const Layer *layer : layers) {
      const std::string layerFile = TfStringReplace(
          file, token, TfStringReplace(layer->name, ":", "_"));
      ok = ok && ((flags & 4) ? WriteTexture(layerFile, *layer, half, flags & 8) :
                                WriteExr(layerFile, {layer}, false, half, comp));
    }
  }
  if (!ok) {
    return -1;
  }
  /* Written once per frame: free the copies (GBs for a 4K frame with many passes). */
  for (Layer &layer : store.layers) {
    layer.pixels = std::vector<float>();
  }
  return int(layers.size());
}
