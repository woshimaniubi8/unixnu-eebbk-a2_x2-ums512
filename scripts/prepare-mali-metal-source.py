#!/usr/bin/env python3
"""Prepare the pinned Viva userspace frontend for the G52/iOS 17 build.

This builds the native transport and an owner-only Metal render probe. It does
not publish a system accelerator: actual render results and shared IOSurface
synchronization remain qualification gates before UI deployment.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

VIVA = "9ebe5e46f74f6d75fce1d76b2ea4ea603cb63637"
MESA = "8e87a503ebd91408c88596d1b9eeb5f4c0b2088d"


def prepare(root):
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if actual != VIVA:
        raise SystemExit(f"Unexpected Viva source: {actual}")
    changes = []
    pending = []

    def emit(relative, data):
        path=root/relative
        before=path.read_bytes() if path.exists() else b''
        pending.append((path,data))
        changes.append(dict(path=relative,before_sha256=hashlib.sha256(before).hexdigest(),
                            after_sha256=hashlib.sha256(data).hexdigest()))

    def edit(relative, replacements):
        path = root / relative
        before = path.read_bytes()
        text = before.decode().replace("\r\n", "\n")
        for old, new, count in replacements:
            if text.count(old) != count:
                raise SystemExit(f"Source drift: {relative}: expected {count} occurrences of {old!r}")
            text = text.replace(old, new)
        modified = text.encode()
        pending.append((path, modified))
        changes.append(dict(path=relative, before_sha256=hashlib.sha256(before).hexdigest(),
                            after_sha256=hashlib.sha256(modified).hexdigest()))

    edit("ios/build.sh", [("arm64-apple-ios16.0", "arm64-apple-ios17.0", 1)])
    native=Path(__file__).resolve().parents[1]/'drivers/SprdPlatform/userspace'
    emit('vgpu/vgpu_iokit.c',(native/'vgpu_native_mali.c').read_bytes()+b'\n#include "native_mali_iokit.inc"\n')
    emit('vgpu/native_mali_iokit.inc',(native/'native_mali_iokit.c').read_bytes())
    emit('vgpu/mali_native_wire.h',(native/'mali_native_wire.h').read_bytes())
    for name in ['native-metal-probe.m','native-metal-probe.metal','native-metal-probe.entitlements','native-metal-surface.inc','native-metal-surface-bridge.inc','native-metal-la08-import.inc']:
        emit('ios/'+name,(native/name).read_bytes())
    edit('vgpu/vgpu.c',[(
        '        const char *env = getenv("VGPU_BACKEND");\n'
        '#if TARGET_OS_IPHONE || defined(VGPU_DEFAULT_IOKIT)\n'
        '        g_backend = &vgpu_backend_iokit;\n'
        '#else\n'
        '        g_backend = &vgpu_backend_mock;\n'
        '#endif\n'
        '        if (env && !strcmp(env, "iokit")) g_backend = &vgpu_backend_iokit;\n'
        '        if (env && !strcmp(env, "mock")) g_backend = &vgpu_backend_mock;',
        '        g_backend = &vgpu_backend_iokit; /* NativeMali only: no simulated execution. */',1)])
    # The Linux dma-buf's seekable size is metadata. A sparse temporary file
    # allocates tmpfs pages on this port and fails with ENOSPC before import.
    # Keep a real per-process fd identity, but query the retained surface's size
    # in the shim instead of allocating a second storage object.
    prime_path='libdrm-xnu/src/xf86drm_xnu.c'
    prime_text=(root/prime_path).read_text().replace('\r\n','\n')
    first=prime_text.index('// A surface fd is a real file descriptor')
    last=prime_text.index('int drmPrimeFDToHandle(',first)
    edit(prime_path,[(prime_text[first:last],
        '#include "native_mali_surface_fd.inc"\n\n',1),
        ('    d->version_minor = 5;',
         '    d->version_minor = 2; /* No timestamp/priority ABI is exposed by NativeMali. */',1),
        ('if (g_surf[i].fd == prime_fd) sf = g_surf[i];',
         'if (g_surf[i].used && g_surf[i].fd == prime_fd) sf = g_surf[i];',1),
        ('if (!sf.fd) { errno = EBADF; return -EBADF; }',
         'if (!sf.used) { errno = EBADF; return -EBADF; }',1)])
    emit('libdrm-xnu/src/native_mali_surface_fd.inc',(native/'native_mali_surface_fd.inc').read_bytes())
    edit('libdrm-xnu/include/xf86drm.h',[(
        'extern int drmPrimeFDToHandle(int fd, int prime_fd, uint32_t *handle);',
        'extern int drmPrimeFDToHandle(int fd, int prime_fd, uint32_t *handle);\n'
        '#ifdef __APPLE__\n'
        'extern int vmg_drm_surface_size(int fd, uint64_t *bytes);\n'
        '#endif',1)])
    mesa_actual=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root/'mesa/src',text=True).strip()
    if mesa_actual!=MESA:
        raise SystemExit(f'Unexpected Mesa source: {mesa_actual}')
    edit('mesa/src/src/panfrost/lib/kmod/pan_kmod.c',[(
        '      size_t size = lseek(fd, 0, SEEK_END);',
        '#ifdef __APPLE__\n'
        '      uint64_t size = 0;\n'
        '      if (vmg_drm_surface_size(fd, &size))\n'
        '         goto err_close_handle;\n'
        '#else\n'
        '      size_t size = lseek(fd, 0, SEEK_END);\n'
        '#endif',1)])
    edit('mesa/src/src/gallium/drivers/panfrost/pan_device.c',[(
        'dev, 128 * 1024 * 1024, PAN_BO_INVISIBLE | PAN_BO_GROWABLE, "Tiler heap"',
        'dev, 16 * 1024 * 1024, PAN_BO_INVISIBLE, "NativeMali committed tiler heap"',1)])
    edit('mesa/src/src/panfrost/lib/kmod/panfrost_kmod.c',[(
        '   props->supported_bo_flags = PAN_KMOD_BO_FLAG_EXECUTABLE |\n'
        '                               PAN_KMOD_BO_FLAG_ALLOC_ON_FAULT |\n'
        '                               PAN_KMOD_BO_FLAG_NO_MMAP;',
        '   props->supported_bo_flags = PAN_KMOD_BO_FLAG_EXECUTABLE |\n'
        '                               PAN_KMOD_BO_FLAG_NO_MMAP;',1)])
    edit('mesa/src/src/gallium/drivers/panfrost/pan_screen.h',[
        ('void (*prepare_shader)(struct panfrost_compiled_shader *,',
         'bool (*prepare_shader)(struct panfrost_compiled_shader *,',1)])
    edit('mesa/src/src/gallium/drivers/panfrost/pan_helpers.c', [
        ('uint64_t\npanfrost_get_index_buffer_bounded(struct panfrost_batch *batch,\n                                  const struct pipe_draw_info *info,\n                                  const struct pipe_draw_start_count_bias *draw,\n                                  unsigned *min_index, unsigned *max_index)\n', 'void\npanfrost_get_index_bounds(struct panfrost_context *ctx,\n                          const struct pipe_draw_info *info,\n                          const struct pipe_draw_start_count_bias *draw,\n                          unsigned *min_index, unsigned *max_index)\n', 1),
        ('   struct panfrost_resource *rsrc = pan_resource(info->index.resource);\n   struct panfrost_context *ctx = batch->ctx;\n', '   struct panfrost_resource *rsrc = pan_resource(info->index.resource);\n', 1),
        ('   /* Note: if index_bounds_valid is set but the bounds are wrong, page faults\n    * (at least on Mali-G52) can be triggered an underflow reading varyings.\n    * Providing invalid index bounds in GLES is implementation-defined\n    * behaviour. This should be fine for now but this needs to be revisited when\n    * wiring up robustness later.\n    */\n', '', 1),
        ('      /* Check the cache */\n', '', 1),
        ('      /* Fallback */\n      u_vbuf_get_minmax_index(&ctx->base, info, draw, min_index, max_index);\n\n      if (!info->has_user_indices)\n         pan_minmax_cache_add(rsrc->index_cache, info->index_size, draw->start,\n                              draw->count, *min_index, *max_index);\n', '      /* Read mapped BO CPU pointer directly; buffer_map submits a GPU blit and waits ~35ms per draw here. */\n      const uint8_t *src_base = NULL;\n      if (info->has_user_indices) {\n         src_base = (const uint8_t *)info->index.user;\n      } else if (rsrc->bo && rsrc->bo->ptr.cpu) {\n         src_base = (const uint8_t *)rsrc->bo->ptr.cpu;\n      }\n      if (src_base) {\n         const uint8_t *ib = src_base + draw->start * info->index_size;\n         unsigned mn = ~0u, mx = 0, cnt = draw->count;\n         if (info->index_size == 2) {\n            const uint16_t *p = (const uint16_t *)ib;\n            for (unsigned k = 0; k < cnt; k++) { unsigned v = p[k]; if (v < mn) mn = v; if (v > mx) mx = v; }\n         } else if (info->index_size == 4) {\n            const uint32_t *p = (const uint32_t *)ib;\n            for (unsigned k = 0; k < cnt; k++) { unsigned v = p[k]; if (v < mn) mn = v; if (v > mx) mx = v; }\n         } else {\n            for (unsigned k = 0; k < cnt; k++) { unsigned v = ib[k]; if (v < mn) mn = v; if (v > mx) mx = v; }\n         }\n         if (mn > mx) mn = mx = 0;\n         *min_index = mn; *max_index = mx;\n         if (!info->has_user_indices)\n            pan_minmax_cache_add(rsrc->index_cache, info->index_size, draw->start,\n                                 draw->count, *min_index, *max_index);\n      } else {\n         *min_index = draw->start;\n         *max_index = draw->start + draw->count - 1;\n      }\n', 1),
        ('\n   return panfrost_get_index_buffer(batch, info, draw);\n', '', 1),
    ])
    edit('mesa/src/src/gallium/drivers/panfrost/pan_context.h', [
        ('uint64_t\npanfrost_get_index_buffer_bounded(struct panfrost_batch *batch,\n                                  const struct pipe_draw_info *info,\n                                  const struct pipe_draw_start_count_bias *draw,\n                                  unsigned *min_index, unsigned *max_index);\n', 'void\npanfrost_get_index_bounds(struct panfrost_context *ctx,\n                          const struct pipe_draw_info *info,\n                          const struct pipe_draw_start_count_bias *draw,\n                          unsigned *min_index, unsigned *max_index);\n', 1),
    ])
    edit('mesa/src/src/gallium/drivers/panfrost/pan_cmdstream.c', [
        ('      batch->indices = panfrost_get_index_buffer_bounded(\n         batch, info, draw, &min_index, &max_index);\n', '      assert(info->index_bounds_valid);\n      batch->indices = panfrost_get_index_buffer(batch, info, draw);\n', 1),
        ('   struct panfrost_context *ctx = pan_context(pipe);\n   struct panfrost_batch *batch = prepare_draw(pipe, info);\n   if (!batch) {\n      mesa_loge("prepare_draw failed");\n      return;\n   }\n\n   struct pipe_draw_info tmp_info = *info;\n', '   struct panfrost_context *ctx = pan_context(pipe);\n', 1),
        ('      panfrost_single_draw_direct(batch, &tmp_info, drawid, &draws[i]);\n', '      struct pipe_draw_info tmp_info = *info;\n      if (draws[i].count && info->instance_count) {\n         if (PAN_ARCH < 9 && info->index_size && !info->index_bounds_valid) {\n            tmp_info.min_index = tmp_info.max_index = 0;\n            panfrost_get_index_bounds(ctx, info, &draws[i],\n                                      &tmp_info.min_index, &tmp_info.max_index);\n            tmp_info.index_bounds_valid = true;\n         }\n\n         struct panfrost_batch *batch = prepare_draw(pipe, &tmp_info);\n         if (!batch) {\n            mesa_loge("prepare_draw failed");\n            return;\n         }\n         panfrost_single_draw_direct(batch, &tmp_info, drawid, &draws[i]);\n      }\n', 1),
        ('static void\nprepare_shader(struct panfrost_compiled_shader *state,\n               struct panfrost_pool *pool, bool upload)\n{\n   PAN_TRACE_FUNC(PAN_TRACE_GL_CMDSTREAM);\n\n#if PAN_ARCH <= 7\n   struct mali_renderer_state_packed *out =\n      (struct mali_renderer_state_packed *)&state->partial_rsd;\n\n   if (upload) {\n      struct pan_ptr ptr = pan_pool_alloc_desc(&pool->base, RENDERER_STATE);\n\n      state->state = panfrost_pool_take_ref(pool, ptr.gpu);\n      out = ptr.cpu;\n   }\n\n   pan_pack(out, RENDERER_STATE, cfg) {\n      pan_shader_prepare_rsd(&state->info, state->bin.gpu, &cfg);\n   }\n#else\n   assert(upload);\n\n   /* The address in the shader program descriptor must be non-null, but\n    * the entire shader program descriptor may be omitted.\n    *\n    * See dEQP-GLES31.functional.compute.basic.empty\n    */\n   if (!state->bin.gpu)\n      return;\n\n   bool vs = (state->info.stage == MESA_SHADER_VERTEX);\n\n#if PAN_ARCH >= 12\n   unsigned nr_variants = vs ? 2 : 1;\n#else\n   bool secondary_enable = (vs && state->info.vs.secondary_enable);\n   unsigned nr_variants = secondary_enable ? 3 : vs ? 2 : 1;\n#endif\n\n   struct pan_ptr ptr =\n      pan_pool_alloc_desc_array(&pool->base, nr_variants, SHADER_PROGRAM);\n\n   state->state = panfrost_pool_take_ref(pool, ptr.gpu);\n\n   struct mali_shader_program_packed *programs = ptr.cpu;\n\n   /* Generic, or IDVS/points */\n   pan_cast_and_pack(&programs[0], SHADER_PROGRAM, cfg) {\n      cfg.stage = pan_shader_stage(&state->info);\n\n      if (cfg.stage == MALI_SHADER_STAGE_FRAGMENT)\n         cfg.fragment_coverage_bitmask_type = MALI_COVERAGE_BITMASK_TYPE_GL;\n#if PAN_ARCH < 12\n      else if (vs)\n         cfg.vertex_warp_limit = MALI_WARP_LIMIT_HALF;\n#endif\n\n      cfg.register_allocation =\n         pan_register_allocation(state->info.work_reg_count);\n      cfg.binary = state->bin.gpu;\n      cfg.preload.r48_r63 = (state->info.preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n\n      if (cfg.stage == MALI_SHADER_STAGE_FRAGMENT)\n         cfg.requires_helper_threads = state->info.contains_barrier;\n   }\n\n   if (!vs)\n      return;\n\n   /* IDVS/triangles */\n   pan_pack(&programs[1], SHADER_PROGRAM, cfg) {\n      cfg.stage = pan_shader_stage(&state->info);\n#if PAN_ARCH < 12\n      cfg.vertex_warp_limit = MALI_WARP_LIMIT_HALF;\n#endif\n      cfg.register_allocation =\n         pan_register_allocation(state->info.work_reg_count);\n      cfg.binary = state->bin.gpu + state->info.vs.no_psiz_offset;\n      cfg.preload.r48_r63 = (state->info.preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n   }\n\n#if PAN_ARCH < 12\n   if (!secondary_enable)\n      return;\n\n   pan_pack(&programs[2], SHADER_PROGRAM, cfg) {\n      unsigned work_count = state->info.vs.secondary_work_reg_count;\n\n      cfg.stage = pan_shader_stage(&state->info);\n      cfg.vertex_warp_limit = MALI_WARP_LIMIT_FULL;\n      cfg.register_allocation = pan_register_allocation(work_count);\n      cfg.binary = state->bin.gpu + state->info.vs.secondary_offset;\n      cfg.preload.r48_r63 = (state->info.vs.secondary_preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n   }\n#endif\n#endif\n}', 'static bool\nprepare_shader(struct panfrost_compiled_shader *state,\n               struct panfrost_pool *pool, bool upload)\n{\n   PAN_TRACE_FUNC(PAN_TRACE_GL_CMDSTREAM);\n\n#if PAN_ARCH <= 7\n   struct mali_renderer_state_packed *out =\n      (struct mali_renderer_state_packed *)&state->partial_rsd;\n\n   if (upload) {\n      struct pan_ptr ptr = pan_pool_alloc_desc(&pool->base, RENDERER_STATE);\n      if (!ptr.cpu || !ptr.gpu) {\n         mesa_loge("Panfrost: failed to allocate renderer state descriptor");\n         return false;\n      }\n\n      state->state = panfrost_pool_take_ref(pool, ptr.gpu);\n      out = ptr.cpu;\n   }\n\n   pan_pack(out, RENDERER_STATE, cfg) {\n      pan_shader_prepare_rsd(&state->info, state->bin.gpu, &cfg);\n   }\n#else\n   assert(upload);\n\n   /* The address in the shader program descriptor must be non-null, but\n    * the entire shader program descriptor may be omitted.\n    *\n    * See dEQP-GLES31.functional.compute.basic.empty\n    */\n   if (!state->bin.gpu)\n      return true;\n\n   bool vs = (state->info.stage == MESA_SHADER_VERTEX);\n\n#if PAN_ARCH >= 12\n   unsigned nr_variants = vs ? 2 : 1;\n#else\n   bool secondary_enable = (vs && state->info.vs.secondary_enable);\n   unsigned nr_variants = secondary_enable ? 3 : vs ? 2 : 1;\n#endif\n\n   struct pan_ptr ptr =\n      pan_pool_alloc_desc_array(&pool->base, nr_variants, SHADER_PROGRAM);\n   if (!ptr.cpu || !ptr.gpu) {\n      mesa_loge("Panfrost: failed to allocate %u shader program descriptors",\n                nr_variants);\n      return false;\n   }\n\n   state->state = panfrost_pool_take_ref(pool, ptr.gpu);\n\n   struct mali_shader_program_packed *programs = ptr.cpu;\n\n   /* Generic, or IDVS/points */\n   pan_cast_and_pack(&programs[0], SHADER_PROGRAM, cfg) {\n      cfg.stage = pan_shader_stage(&state->info);\n\n      if (cfg.stage == MALI_SHADER_STAGE_FRAGMENT)\n         cfg.fragment_coverage_bitmask_type = MALI_COVERAGE_BITMASK_TYPE_GL;\n#if PAN_ARCH < 12\n      else if (vs)\n         cfg.vertex_warp_limit = MALI_WARP_LIMIT_HALF;\n#endif\n\n      cfg.register_allocation =\n         pan_register_allocation(state->info.work_reg_count);\n      cfg.binary = state->bin.gpu;\n      cfg.preload.r48_r63 = (state->info.preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n\n      if (cfg.stage == MALI_SHADER_STAGE_FRAGMENT)\n         cfg.requires_helper_threads = state->info.contains_barrier;\n   }\n\n   if (!vs)\n      return true;\n\n   /* IDVS/triangles */\n   pan_pack(&programs[1], SHADER_PROGRAM, cfg) {\n      cfg.stage = pan_shader_stage(&state->info);\n#if PAN_ARCH < 12\n      cfg.vertex_warp_limit = MALI_WARP_LIMIT_HALF;\n#endif\n      cfg.register_allocation =\n         pan_register_allocation(state->info.work_reg_count);\n      cfg.binary = state->bin.gpu + state->info.vs.no_psiz_offset;\n      cfg.preload.r48_r63 = (state->info.preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n   }\n\n#if PAN_ARCH < 12\n   if (!secondary_enable)\n      return true;\n\n   pan_pack(&programs[2], SHADER_PROGRAM, cfg) {\n      unsigned work_count = state->info.vs.secondary_work_reg_count;\n\n      cfg.stage = pan_shader_stage(&state->info);\n      cfg.vertex_warp_limit = MALI_WARP_LIMIT_FULL;\n      cfg.register_allocation = pan_register_allocation(work_count);\n      cfg.binary = state->bin.gpu + state->info.vs.secondary_offset;\n      cfg.preload.r48_r63 = (state->info.vs.secondary_preload >> 48);\n      cfg.flush_to_zero_mode = panfrost_ftz_mode(&state->info);\n   }\n#endif\n#endif\n\n   return true;\n}', 1),
    ])
    edit("driver/vmg_screen.c", [
        ('if (dev->screen && strstr(dev->screen->get_name(dev->screen), "Mali-G57")) g_gpu_product_id = 0x9093;',
         'if (dev->screen && strstr(dev->screen->get_name(dev->screen), "Mali-G52")) g_gpu_product_id = 0x7402;\n'
         '        else {\n'
         '            snprintf(error, error_size, "G52 frontend: unexpected physical GPU");\n'
         '            if (dev->screen) dev->screen->destroy(dev->screen);\n'
         '            vgpu_close(dev->fd); free(dev); return NULL;\n'
         '        }', 1),
        ('vmg_isa_options_from_env(&iopt);',
         'memset(&iopt, 0, sizeof(iopt)); /* G52 v7: AIR -> NIR -> Mesa Bifrost, never the G57 v9 encoder. */', 2),
        ('        if (!res) {\n'
         '            templ.bind &= ~(unsigned)PIPE_BIND_SHARED;\n'
         '            res = dev->screen->resource_create(dev->screen, &templ);\n'
         '            if (!res) return NULL;\n'
         '            vmg_texture *t = texture_wrap(res, d);\n'
         '            t->surface_id = surface_id; t->plane = plane; t->surface_copy = true;\n'
         '            t->surface = (void *)IOSurfaceLookup(surface_id);\n'
         '            return t;\n'
         '        }\n'
         '    } else {\n'
         '        // llvmpipe:',
         '        if (!res) return NULL; /* NativeMali requires the original surface pages, no CPU copy. */\n'
         '    } else {\n'
         '        // llvmpipe:',1),
        ('pitch not 64-aligned, copied (texture','pitch not 64-aligned, rejected (texture',1),
        ('import refused, copied (texture','import refused, rejected (texture',1),
    ])
    edit("driver/metal/VMDevice.m", [
        ('    const char *strict = getenv("VMG_ISA_STRICT"), *isa = getenv("VMG_ISA");\n'
         "    if (!failure || !strict || *strict == '0' || !isa || *isa == '0') return NO;",
         '    if (!failure) return NO; /* Report rejected pipelines instead of successful inert states. */', 1),
    ])
    for path, modified in pending:
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(modified)
    record = dict(upstream_repository="https://github.com/Nik300/viva-gpu", upstream_commit=VIVA,
                  mesa_commit=MESA, target="arm64-apple-ios17.0", gpu_product_id="0x7402",
                  compiler_path="AIR -> NIR -> Mesa Bifrost v7", direct_valhall_v9_enabled=False,
                  transport='NativeMali type-0 connection, selectors 1-10/12-15',
                  vgpu_version='1.0',drm_panfrost_version='1.2',tiler_heap_committed_bytes=16*1024*1024,
                  mock_selectable=False,iosurface_import_compiled=True,iosurface_cpu_copy_fallback=False,
                  iosurface_import_qualified=False,metal_probe='native-metal-probe',
                  prime_metadata_storage='retained original IOSurface size, real /dev/null descriptor; no tmpfs file',
                  unsuccessful_pipelines_return_error=True, runtime_qualified=False, deployed=False, changes=changes)
    (root / "g52-source-receipt.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source.resolve()), indent=2))
