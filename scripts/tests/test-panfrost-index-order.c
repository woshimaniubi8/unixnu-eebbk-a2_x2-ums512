/* SPDX-License-Identifier: MIT */
/* Scheduling-only regression. The included function is extracted from the
 * staged, pinned Mesa source; this fixture does not simulate GPU rendering. */
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#define PAN_ARCH 7
#define PAN_DIRTY_DRAWID 1
struct pipe_context { unsigned unused; };
struct pipe_draw_info {
    unsigned instance_count, index_size, min_index, max_index;
    bool index_bounds_valid, increment_draw_id;
};
struct pipe_draw_start_count_bias { unsigned start, count; };
struct panfrost_batch { bool viewport; };
struct panfrost_context { unsigned dirty; };
static struct panfrost_context context;
static struct panfrost_batch batch;
static unsigned prepares, scans, draws_done, failures;
static unsigned expected_id[3], expected_min[3], expected_max[3];
static bool fail_prepare, expect_bounds;
static struct panfrost_context *pan_context(struct pipe_context *pipe)
{
    assert(pipe); return &context;
}
static struct panfrost_batch *prepare_draw(struct pipe_context *pipe,
    const struct pipe_draw_info *info)
{
    assert(pipe && info); ++prepares;
    if(fail_prepare)return NULL;
    batch.viewport=true;
    return &batch;
}
static void mesa_loge(const char *message) { assert(message); ++failures; }
static void panfrost_get_index_bounds(struct panfrost_context *ctx,
    const struct pipe_draw_info *info,
    const struct pipe_draw_start_count_bias *draw, unsigned *min, unsigned *max)
{
    assert(ctx==&context && !info->index_bounds_valid);
    ++scans;
    batch.viewport=false; /* Synchronized map retired and cleaned the batch. */
    *min=draw->start; *max=draw->start+draw->count-1;
}
static void panfrost_single_draw_direct(struct panfrost_batch *b,
    const struct pipe_draw_info *info, unsigned id,
    const struct pipe_draw_start_count_bias *draw)
{
#ifdef LEGACY
    if(info->index_size && !info->index_bounds_valid) {
        unsigned min,max;
        panfrost_get_index_bounds(&context,info,draw,&min,&max);
    }
#endif
    assert(draw->count && info->instance_count);
    assert(b->viewport && "index scan retired the batch after prepare_draw");
    assert(id==expected_id[draws_done]);
    if(expect_bounds) {
        assert(info->index_bounds_valid);
        assert(info->min_index==expected_min[draws_done]);
        assert(info->max_index==expected_max[draws_done]);
    } else assert(!info->index_size);
    ++draws_done;
}
#include "pan-multidraw.inc"
int main(void)
{
    struct pipe_context pipe={0};
    struct pipe_draw_info info={.instance_count=1,.index_size=2,.increment_draw_id=true};
    const struct pipe_draw_start_count_bias draws[]={{2,4},{7,0},{20,3}};
    expect_bounds=true;
    expected_id[0]=10; expected_id[1]=12;
    expected_min[0]=2; expected_max[0]=5;
    expected_min[1]=20; expected_max[1]=22;
    panfrost_multi_draw_direct(&pipe,&info,10,draws,3);
    assert(draws_done==2 && scans==2 && prepares==2 && context.dirty);
    assert(!info.index_bounds_valid);
    draws_done=0; info.index_bounds_valid=true; info.min_index=11; info.max_index=18;
    expected_min[0]=11; expected_max[0]=18;
    panfrost_multi_draw_direct(&pipe,&info,10,draws,1);
    assert(draws_done==1 && scans==2 && prepares==3);
    draws_done=0; info.index_size=0; expect_bounds=false;
    panfrost_multi_draw_direct(&pipe,&info,10,draws,1);
    assert(draws_done==1 && scans==2 && prepares==4);
    fail_prepare=true;
    panfrost_multi_draw_direct(&pipe,&info,10,draws,3);
    assert(draws_done==1 && failures==1 && prepares==5);
    info.instance_count=0;
    panfrost_multi_draw_direct(&pipe,&info,10,draws,3);
    assert(draws_done==1 && scans==2 && prepares==5);
    puts("PASS: scan precedes state emission; per-draw bounds, empty draws and preparation failures.");
}
