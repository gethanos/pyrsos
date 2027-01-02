/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* The part of the sound on macOS that may not be late (decision 0183).

   CoreAudio asks for sound, or brings it, on a thread of its own with a deadline of a few
   milliseconds, which a program in Python cannot promise to meet. So that thread runs only
   pyrsos_sound_cycle, which copies between CoreAudio's buffers and a ring of 16-bit frames
   with one channel, and never waits. The gateway's own thread fills the ring, or empties
   it, when it gets to it. Everything else, also every other call to CoreAudio, is in
   src/pyrsos/gateway/sound/coreaudio.py.

   The ring lies in memory that the caller gives and frees. Frames are counted from the
   first one on and never start again. One thread puts frames in and one takes them out:
   "written" belongs to the first and "read" to the second. */

#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>

#define SHOWN __attribute__((visibility("default")))
#define INTERFACE 2

/* CoreAudio's own, from CoreAudioBaseTypes.h. */
typedef struct {
  double sample_time;
  uint64_t host_time;
  double rate_scalar;
  uint64_t word_clock_time;
  uint8_t smpte[24];
  uint32_t flags;
  uint32_t reserved;
} Time;

typedef struct {
  uint32_t channels;
  uint32_t bytes;
  float *data;
} Buffer;

typedef struct {
  uint32_t count;
  Buffer buffers[];
} Buffers;

typedef struct {
  _Atomic uint64_t written, read;
  _Atomic uint64_t dropped; /* playback: what is before it is thrown away */
  _Atomic uint32_t turn;    /* odd while the next two are changed */
  _Atomic uint64_t frame;   /* the first frame of the last cycle, */
  _Atomic uint64_t host;    /* and when it is, or was, at the card */
  _Atomic uint32_t going;
  _Atomic uint32_t dry; /* playback ran out of sound, captured sound found no room, or the
                           card went on without some of it */
  double next;          /* the card's own count at the next cycle; only its thread uses it */
  uint32_t plays;
  uint32_t size; /* in frames */
  int16_t sound[];
} Ring;

SHOWN int pyrsos_sound_interface(void) { return INTERFACE; }

SHOWN uint64_t pyrsos_sound_bytes(uint32_t frames) {
  return sizeof(Ring) + frames * sizeof(int16_t);
}

/* "ring" is zeros. */
SHOWN void pyrsos_sound_make(Ring *ring, uint32_t frames, int plays) {
  ring->size = frames;
  ring->plays = plays != 0;
}

static uint64_t first_waiting(Ring *ring) {
  uint64_t read = atomic_load(&ring->read), dropped = atomic_load(&ring->dropped);
  return dropped > read ? dropped : read;
}

/* Frames in the ring, without what was dropped. */
SHOWN uint32_t pyrsos_sound_waiting(Ring *ring) {
  uint64_t first = first_waiting(ring), written = atomic_load(&ring->written);
  return written > first ? (uint32_t)(written - first) : 0;
}

/* Frames that can be written now. What was dropped counts until the card's thread is past it. */
SHOWN uint32_t pyrsos_sound_room(Ring *ring) {
  return ring->size - (uint32_t)(atomic_load(&ring->written) - atomic_load(&ring->read));
}

SHOWN void pyrsos_sound_go(Ring *ring, int on) { atomic_store(&ring->going, on != 0); }
SHOWN int pyrsos_sound_going(Ring *ring) { return (int)atomic_load(&ring->going); }
SHOWN int pyrsos_sound_dry(Ring *ring) { return (int)atomic_load(&ring->dry); }

/* Stops, and lets go what waits; "going" starts it again. */
SHOWN void pyrsos_sound_drop(Ring *ring) {
  atomic_store(&ring->going, 0);
  if (ring->plays)
    atomic_store(&ring->dropped, atomic_load(&ring->written));
  else
    atomic_store(&ring->read, atomic_load(&ring->written));
  atomic_store(&ring->dry, 0);
}

static void copy_in(Ring *ring, uint64_t at, const int16_t *sound, uint32_t frames) {
  uint32_t start = (uint32_t)(at % ring->size), first = ring->size - start;
  if (first > frames) first = frames;
  memcpy(ring->sound + start, sound, first * sizeof *sound);
  memcpy(ring->sound, sound + first, (frames - first) * sizeof *sound);
}

SHOWN uint32_t pyrsos_sound_write(Ring *ring, const int16_t *sound, uint32_t frames) {
  uint32_t room = pyrsos_sound_room(ring);
  uint64_t written = atomic_load(&ring->written);
  if (frames > room) frames = room;
  copy_in(ring, written, sound, frames);
  atomic_store(&ring->written, written + frames);
  return frames;
}

SHOWN uint32_t pyrsos_sound_read(Ring *ring, int16_t *sound, uint32_t frames) {
  uint32_t waiting = pyrsos_sound_waiting(ring);
  uint64_t read = atomic_load(&ring->read);
  if (frames > waiting) frames = waiting;
  for (uint32_t i = 0; i < frames; i++) sound[i] = ring->sound[(read + i) % ring->size];
  atomic_store(&ring->read, read + frames);
  return frames;
}

/* Where the card was in its last cycle, and how much was taken out or put in by then.
   0: there was no cycle yet. */
SHOWN int pyrsos_sound_place(Ring *ring, uint64_t *frame, uint64_t *host) {
  for (;;) {
    uint32_t turn = atomic_load(&ring->turn);
    *frame = atomic_load(&ring->frame);
    *host = atomic_load(&ring->host);
    if (!(turn & 1) && turn == atomic_load(&ring->turn)) return turn != 0;
  }
}

SHOWN uint64_t pyrsos_sound_written(Ring *ring) { return atomic_load(&ring->written); }
SHOWN uint64_t pyrsos_sound_taken(Ring *ring) { return atomic_load(&ring->read); }

/* ------------------------------------------------------------ the card's thread */

static void here(Ring *ring, uint64_t frame, uint64_t host) {
  atomic_fetch_add(&ring->turn, 1);
  atomic_store(&ring->frame, frame);
  atomic_store(&ring->host, host);
  atomic_fetch_add(&ring->turn, 1);
}

/* A computer that was held up makes CoreAudio leave out some cycles and go on. Nothing was
   played or heard for as long, and the card's own count of frames jumps. */
static int left_out(Ring *ring, const Time *when, uint32_t frames) {
  double expected = ring->next, away = when->sample_time - expected;
  if (!(when->flags & 1)) return 0;
  ring->next = when->sample_time + frames;
  return expected != 0 && (away > frames / 2.0 || away < frames / -2.0);
}

static void broken(Ring *ring) {
  atomic_store(&ring->going, 0);
  atomic_store(&ring->dry, 1);
}

/* The frames in a cycle; 0 where there is nothing to do. */
static uint32_t frames_in(const Buffers *buffers) {
  if (!buffers || !buffers->count || !buffers->buffers[0].channels) return 0;
  return buffers->buffers[0].bytes / (buffers->buffers[0].channels * sizeof(float));
}

/* One channel of sound goes to the first two of the card. The rest stays silent, as
   CoreAudio hands it over. */
static void play(Ring *ring, Buffers *out, uint64_t host, int gap) {
  uint32_t frames = frames_in(out), taken = 0;
  uint64_t read = first_waiting(ring);
  here(ring, read, host);
  if (gap && atomic_load(&ring->going)) broken(ring);
  if (atomic_load(&ring->going)) {
    uint64_t waiting = atomic_load(&ring->written) - read;
    uint32_t channel = 0;
    taken = waiting < frames ? (uint32_t)waiting : frames;
    for (uint32_t b = 0; b < out->count && channel < 2; b++) {
      Buffer *buffer = &out->buffers[b];
      for (uint32_t c = 0; c < buffer->channels && channel < 2; c++, channel++)
        for (uint32_t i = 0; buffer->data && i < taken; i++)
          buffer->data[i * buffer->channels + c] =
              (float)ring->sound[(read + i) % ring->size] / 32768.0f;
    }
    if (taken < frames) broken(ring);
  }
  atomic_store(&ring->read, read + taken);
}

/* The first channel of the card is what the modem hears. */
static void capture(Ring *ring, const Buffers *in, uint64_t host, int gap) {
  uint32_t frames = frames_in(in);
  uint64_t written = atomic_load(&ring->written);
  here(ring, written, host);
  if (!atomic_load(&ring->going)) return;
  if (gap || frames > pyrsos_sound_room(ring)) {
    broken(ring);
    return;
  }
  const Buffer *buffer = &in->buffers[0];
  for (uint32_t i = 0; i < frames; i++) {
    float value = buffer->data ? buffer->data[i * buffer->channels] * 32768.0f : 0.0f;
    value = value > 32767.0f ? 32767.0f : value < -32768.0f ? -32768.0f : value;
    ring->sound[(written + i) % ring->size] = (int16_t)lrintf(value);
  }
  atomic_store(&ring->written, written + frames);
}

/* An AudioDeviceIOProc. "ring" is what it was registered with. */
SHOWN int32_t pyrsos_sound_cycle(uint32_t device, const Time *now, const Buffers *in,
                                 const Time *in_time, Buffers *out, const Time *out_time,
                                 Ring *ring) {
  (void)device;
  const Time *when = ring->plays ? out_time : in_time;
  uint32_t frames = ring->plays ? frames_in(out) : frames_in(in);
  if (!frames || !when) return 0;
  uint64_t host = when->flags & 2 ? when->host_time : now->host_time;
  int gap = left_out(ring, when, frames);
  if (ring->plays)
    play(ring, out, host, gap);
  else
    capture(ring, in, host, gap);
  return 0;
}
