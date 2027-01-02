/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Regression test: a controller that refuses XRGB8888 gets the same picture as
 * ARGB8888, and every other controller keeps XRGB8888. */
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

#define drmIoctl mock_ioctl
#define drmModeAddFB mock_add_fb
#define drmModeAddFB2 mock_add_fb2
#define drmModeRmFB mock_rm_fb
#define drmModeDirtyFB mock_dirty_fb
#define drmModeGetCrtc mock_get_crtc
#define drmModeFreeCrtc mock_free_crtc
#define drmSetClientCap mock_set_cap
#define drmModeSetCrtc mock_set_crtc

int mock_ioctl (int, unsigned long, void *);
int mock_add_fb (int, uint32_t, uint32_t, uint8_t, uint8_t, uint32_t, uint32_t, uint32_t *);
int mock_add_fb2 (int, uint32_t, uint32_t, uint32_t, const uint32_t[4], const uint32_t[4],
                  const uint32_t[4], uint32_t *, uint32_t);
int mock_rm_fb (int, uint32_t);
int mock_dirty_fb (int, uint32_t, drmModeClipPtr, uint32_t);
drmModeCrtcPtr mock_get_crtc (int, uint32_t);
void mock_free_crtc (drmModeCrtcPtr);
int mock_set_cap (int, uint64_t, uint64_t);
int mock_set_crtc (int, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t *, int,
                   drmModeModeInfoPtr);

#include "src/plugins/renderers/drm/plugin.c"

#define W 64
#define H 40
/* Rows in the frame buffer are longer than the picture is wide. */
#define STRIDE (W + 16)
#define MAX_FB 64

enum { FREE, XRGB, ARGB };

static int format[MAX_FB];
static uint32_t pixels[STRIDE * H];
static uint32_t shown, dirty_id;
static bool dirty_all;
static int mode_sets, live_handles;
static bool refuse_xrgb, refuse_all;
static int error = -EINVAL;
static drmModeCrtc crtc = { .crtc_id = 20 };

static int add_fb (int fmt, uint32_t width, uint32_t height, uint32_t pitch,
                   uint32_t handle, uint32_t *id)
{
        static uint32_t next = 1;

        assert (width == W && height == H && pitch == STRIDE * 4 && handle == 5);
        assert (next < MAX_FB);
        format[next] = fmt;
        *id = next++;
        return 0;
}

static int live_fbs (void)
{
        int i, count = 0;

        for (i = 0; i < MAX_FB; i++)
                count += format[i] != FREE;
        return count;
}

int mock_ioctl (int fd, unsigned long request, void *arg)
{
        assert (fd == 7);
        if (request == DRM_IOCTL_MODE_CREATE_DUMB) {
                struct drm_mode_create_dumb *create = arg;

                create->handle = 5;
                create->pitch = STRIDE * 4;
                create->size = sizeof (pixels);
                live_handles++;
        } else {
                assert (request == DRM_IOCTL_MODE_DESTROY_DUMB);
                live_handles--;
        }
        return 0;
}

int mock_add_fb (int fd, uint32_t width, uint32_t height, uint8_t depth, uint8_t bpp,
                 uint32_t pitch, uint32_t handle, uint32_t *id)
{
        assert (fd == 7 && depth == 24 && bpp == 32);
        return add_fb (XRGB, width, height, pitch, handle, id);
}

int mock_add_fb2 (int fd, uint32_t width, uint32_t height, uint32_t fourcc,
                  const uint32_t handles[4], const uint32_t pitches[4],
                  const uint32_t offsets[4], uint32_t *id, uint32_t flags)
{
        /* DRM_FORMAT_ARGB8888 */
        assert (fd == 7 && fourcc == 0x34325241 && offsets[0] == 0 && flags == 0);
        assert (!handles[1] && !pitches[1]);
        return add_fb (ARGB, width, height, pitches[0], handles[0], id);
}

int mock_rm_fb (int fd, uint32_t id)
{
        assert (fd == 7 && id < MAX_FB && format[id] != FREE);
        /* Removing the frame buffer on screen turns the controller off. */
        if (shown == id)
                shown = 0;
        format[id] = FREE;
        return 0;
}

int mock_dirty_fb (int fd, uint32_t id, drmModeClipPtr clips, uint32_t num_clips)
{
        assert (fd == 7 && num_clips >= 1 && format[id] != FREE);
        dirty_id = id;
        dirty_all = num_clips == 1 && clips->x1 == 0 && clips->y1 == 0 &&
                    clips->x2 == W && clips->y2 == H;
        return 0;
}

drmModeCrtcPtr mock_get_crtc (int fd, uint32_t id)
{
        assert (fd == 7 && id == 20);
        crtc.buffer_id = shown;
        return &crtc;
}

void mock_free_crtc (drmModeCrtcPtr c)
{
        assert (c == &crtc);
}

/* No atomic modesetting: no inherited HDR state to reset. */
int mock_set_cap (int fd, uint64_t cap, uint64_t value)
{
        (void) fd; (void) cap; (void) value;
        return -1;
}

int mock_set_crtc (int fd, uint32_t id, uint32_t buffer, uint32_t x, uint32_t y,
                   uint32_t *connectors, int count, drmModeModeInfoPtr mode)
{
        int i;

        assert (fd == 7 && id == 20 && !x && !y && mode);
        assert (count == 2 && connectors[0] == 10 && connectors[1] == 11);
        assert (buffer < MAX_FB && format[buffer] != FREE);
        mode_sets++;
        if (refuse_all || (refuse_xrgb && format[buffer] == XRGB))
                return error;
        /* Never a frame with see-through pixels, not even the first one. */
        for (i = 0; format[buffer] == ARGB && i < W * H; i++)
                assert (pixels[i / W * STRIDE + i % W] >> 24 == 0xff);
        shown = buffer;
        return 0;
}

static ply_renderer_backend_t backend = { .device_fd = 7, .is_active = true,
                                          .requires_explicit_flushing = true };
static ply_renderer_head_t head;

static void head_setup (void)
{
        ply_rectangle_t area = { .x = 8, .y = 8, .width = 8, .height = 8 };
        ply_renderer_buffer_t *buffer;

        memset (pixels, 0, sizeof (pixels));
        shown = 0;
        mode_sets = 0;
        memset (&head, 0, sizeof (head));
        head.backend = &backend;
        head.controller_id = 20;
        head.area.width = W;
        head.area.height = H;
        head.connector_ids = ply_array_new (PLY_ARRAY_ELEMENT_TYPE_UINT32);
        ply_array_add_uint32_element (head.connector_ids, 10);
        ply_array_add_uint32_element (head.connector_ids, 11);
        head.pixel_buffer = ply_pixel_buffer_new (W, H);
        ply_region_clear (ply_pixel_buffer_get_updated_areas (head.pixel_buffer));

        /* Everything ply_renderer_head_map() does, on memory of our own. */
        head.scan_out_buffer_id = create_output_buffer (&backend, W, H, &head.row_stride);
        assert (head.scan_out_buffer_id != 0);
        buffer = get_buffer_from_id (&backend, head.scan_out_buffer_id);
        buffer->map_address = pixels;
        head.scan_out_buffer_needs_reset = true;

        /* Only part of the screen is drawn on. */
        ply_pixel_buffer_fill_with_hex_color (head.pixel_buffer, &area, 0x123456);
}

static void head_teardown (void)
{
        get_buffer_from_id (&backend, head.scan_out_buffer_id)->map_address = MAP_FAILED;
        destroy_output_buffer (&backend, head.scan_out_buffer_id);
        ply_array_free (head.connector_ids);
        ply_pixel_buffer_free (head.pixel_buffer);
        assert (live_fbs () == 0 && live_handles == 0);
}

static void draw (long x, uint32_t color)
{
        ply_rectangle_t area = { .x = x, .y = 20, .width = 4, .height = 4 };

        ply_pixel_buffer_fill_with_hex_color (head.pixel_buffer, &area, color);
        flush_head (&backend, &head);
}

int main (void)
{
        uint32_t xrgb_id;

        backend.output_buffers = ply_hashtable_new (ply_hashtable_direct_hash,
                                                    ply_hashtable_direct_compare);

        /* XRGB8888 works: nothing else is tried, the pixels are copied as they are. */
        head_setup ();
        flush_head (&backend, &head);
        assert (shown != 0 && format[shown] == XRGB && mode_sets == 1);
        assert (pixels[0] == 0 && pixels[10 * STRIDE + 10] == 0xff123456);
        head_teardown ();

        /* XRGB8888 refused: shown as ARGB8888, one frame buffer left. */
        refuse_xrgb = true;
        head_setup ();
        xrgb_id = head.scan_out_buffer_id;
        flush_head (&backend, &head);
        if (shown == 0) {
                puts ("FAIL: the controller refused XRGB8888 and shows nothing");
                return 1;
        }
        assert (format[shown] == ARGB && mode_sets == 2 && live_fbs () == 1);
        assert (shown == head.scan_out_buffer_id && dirty_id == shown && dirty_all);
        assert (get_buffer_from_id (&backend, xrgb_id) == NULL);
        assert (pixels[0] == 0xff000000 && pixels[10 * STRIDE + 10] == 0xff123456);

        /* Later frames go to the same buffer, without another mode set. */
        draw (30, 0xabcdef);
        assert (mode_sets == 2 && dirty_id == shown && !dirty_all && pixels[21 * STRIDE + 31] == 0xffabcdef);

        /* See-through pixels in the picture still arrive opaque. */
        ply_pixel_buffer_get_argb32_data (head.pixel_buffer)[20 * W + 41] = 0x40102030;
        ply_region_add_rectangle (ply_pixel_buffer_get_updated_areas (head.pixel_buffer),
                                  &(ply_rectangle_t) { .x = 40, .y = 20, .width = 4, .height = 1 });
        flush_head (&backend, &head);
        assert (pixels[20 * STRIDE + 41] == 0xff102030 && pixels[20 * STRIDE + 42] == 0xff000000);

        /* Somebody else's buffer on screen: ours comes back in one mode set. */
        shown = 0;
        draw (50, 0x010203);
        assert (shown == head.scan_out_buffer_id && mode_sets == 3);
        head_teardown ();

        /* Both formats refused: nothing leaks, and it is tried again. */
        refuse_all = true;
        head_setup ();
        flush_head (&backend, &head);
        draw (30, 0xabcdef);
        assert (shown == 0 && mode_sets == 4 && live_fbs () == 1);
        refuse_all = false;
        draw (30, 0xabcdef);
        assert (shown != 0 && format[shown] == ARGB && live_fbs () == 1);
        head_teardown ();

        /* Not our turn on the device: that says nothing about the format. */
        refuse_all = true;
        error = -EACCES;
        head_setup ();
        flush_head (&backend, &head);
        assert (shown == 0 && mode_sets == 1);
        refuse_all = refuse_xrgb = false;
        draw (30, 0xabcdef);
        assert (shown != 0 && format[shown] == XRGB);
        head_teardown ();

        ply_hashtable_free (backend.output_buffers);
        puts ("PASS: ARGB8888 only where XRGB8888 is refused, opaque, nothing leaked");
        return 0;
}
