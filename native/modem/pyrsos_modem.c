/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* The modes of Pyrsos over codec2's OFDM modem, as a small library (decision 0135).

   A caller asks for a mode by its name and sees no structure of codec2. A mode is
   one of codec2's own or its settings below; they define what is transmitted, so a
   change to a mode that is in use is a change of the waveform. One modem sends and
   receives bursts of one mode. The functions keep nothing outside the modem they
   are given. */

#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "H_1024_2048_4f.h"
#include "H_256_768_22.h"
#include "H_4096_8192_3d.h"
#include "freedv_api.h"
#include "freedv_api_internal.h"
#include "interldpc.h"
#include "ofdm_internal.h"

#define EXPORT __attribute__((visibility("default")))
#define INTERFACE 1 /* of the functions below, checked by the caller */
#define CRC_BYTES 2

/* What a mode changes in the settings of codec2's mode BASE; 0 or NULL keeps them. */
struct mode {
  const char *name, *base;
  int frames;           /* of a burst, without its preamble and postamble */
  const char *code;     /* the error correction, one of those below */
  const char *word;     /* the unique word, by which a receiver knows its mode */
  int word_errors;      /* accepted in it */
  float threshold;      /* of the correlation with the preamble */
  int preamble_seed;    /* so that no other mode's receiver starts on its bursts */
};

static const struct mode modes[] = {
    {.name = "DATAC4", .base = "datac4"},
    {.name = "DATAC3", .base = "datac3"},
    {.name = "DATAC1", .base = "datac1"},
    /* 30 bytes on DATAC4's carriers */
    {.name = "N30", .base = "datac4", .frames = 25, .code = "H_256_768_22",
     .threshold = 0.40f, .preamble_seed = 542},
    /* 54 and 30 bytes on DATAC3's carriers */
    {.name = "C54", .base = "datac3", .frames = 21, .preamble_seed = 656},
    {.name = "C30", .base = "datac3", .frames = 11, .code = "H_256_768_22",
     .word = "110010101111000011110000", .word_errors = 6, .preamble_seed = 376},
};

#define CODE(name)                                                            \
  {#name, name##_MAX_ITER, 0, 1, 1, name##_CODELENGTH,                        \
   name##_NUMBERPARITYBITS, name##_NUMBERROWSHCOLS, name##_MAX_ROW_WEIGHT,    \
   name##_MAX_COL_WEIGHT, (uint16_t *)name##_H_rows, (uint16_t *)name##_H_cols}

static const struct LDPC codes[] = {
    CODE(H_256_768_22), CODE(H_1024_2048_4f), CODE(H_4096_8192_3d)};

/* In place of codec2's ldpc_codes.c, which holds the codes of all its modes. */
void ldpc_codes_setup(struct LDPC *ldpc, char name[]) {
  for (size_t i = 0; i < sizeof codes / sizeof codes[0]; i++)
    if (!strcmp(codes[i].name, name)) {
      *ldpc = codes[i];
      set_up_ldpc_constants(ldpc, ldpc->CodeLength, ldpc->NumberParityBits);
      return;
    }
  assert(!"a mode names a code that is not here");
}

/* Voice, its text and FSK are not in this library. codec2 calls the first with
   NULL as it closes a modem and the second as it opens one, and has calls of the
   others in branches that no mode here takes. */
void codec2_destroy(struct CODEC2 *voice) { assert(voice == NULL); }

void varicode_decode_init(struct VARICODE_DEC *state, int code_num) {
  state->code_num = code_num;
}

void freedv_tx_fsk_ldpc_data_preamble(struct freedv *f, COMP mod_out[], int bits,
                                      int samples) {
  (void)f, (void)mod_out, (void)bits, (void)samples;
  assert(!"FSK is not in this library");
}

int varicode_encode(short bits[], char text[], int max_bits, int size, int code_num) {
  (void)bits, (void)text, (void)max_bits, (void)size, (void)code_num;
  assert(!"no mode here sends text");
  return 0;
}

int varicode_decode(struct VARICODE_DEC *state, char text[], short bits[], int max_text,
                    int size) {
  (void)state, (void)text, (void)bits, (void)max_text, (void)size;
  return 0;
}

struct pyrsos_modem {
  struct freedv *freedv;
  int payload_bytes;
};

EXPORT int pyrsos_modem_interface(void) { return INTERFACE; }

/* NULL when there is no mode of this name. */
EXPORT struct pyrsos_modem *pyrsos_modem_open(const char *name) {
  const struct mode *mode = NULL;
  for (size_t i = 0; i < sizeof modes / sizeof modes[0]; i++)
    if (!strcmp(modes[i].name, name)) mode = &modes[i];
  if (mode == NULL) return NULL;

  struct OFDM_CONFIG config;
  memset(&config, 0, sizeof config);
  ofdm_init_mode((char *)mode->base, &config);
  if (mode->frames) config.np = mode->frames;
  if (mode->code) config.codename = (char *)mode->code;
  if (mode->word) {
    config.nuwbits = (int)strlen(mode->word);
    config.bad_uw_errors = mode->word_errors;
    memset(config.tx_uw, 0, sizeof config.tx_uw);
    for (int i = 0; i < config.nuwbits; i++) config.tx_uw[i] = mode->word[i] == '1';
  }
  if (mode->threshold > 0) config.timing_mx_thresh = mode->threshold;
  config.preamble_seed = mode->preamble_seed;

  struct freedv_advanced advanced = {.config = &config};
  struct pyrsos_modem *modem = calloc(1, sizeof *modem);
  if (modem == NULL) return NULL;
  modem->freedv = freedv_open_advanced(FREEDV_MODE_DATA_CUSTOM, &advanced);
  if (modem->freedv == NULL) {
    free(modem);
    return NULL;
  }
  freedv_set_frames_per_burst(modem->freedv, 1);
  modem->payload_bytes = freedv_get_bits_per_modem_frame(modem->freedv) / 8 - CRC_BYTES;
  return modem;
}

EXPORT void pyrsos_modem_close(struct pyrsos_modem *modem) {
  freedv_close(modem->freedv);
  free(modem);
}

EXPORT int pyrsos_modem_payload_bytes(const struct pyrsos_modem *modem) {
  return modem->payload_bytes;
}

EXPORT int pyrsos_modem_burst_samples(const struct pyrsos_modem *modem) {
  return freedv_get_n_tx_preamble_modem_samples(modem->freedv) +
         freedv_get_n_tx_modem_samples(modem->freedv) +
         freedv_get_n_tx_postamble_modem_samples(modem->freedv);
}

/* PAYLOAD has payload_bytes, SAMPLES has room for burst_samples. */
EXPORT void pyrsos_modem_modulate(struct pyrsos_modem *modem, const uint8_t *payload,
                                  int16_t *samples) {
  uint8_t frame[modem->payload_bytes + CRC_BYTES];
  memcpy(frame, payload, modem->payload_bytes);
  unsigned short crc = freedv_gen_crc16(frame, modem->payload_bytes);
  frame[modem->payload_bytes] = crc >> 8;
  frame[modem->payload_bytes + 1] = crc & 0xff;
  samples += freedv_rawdatapreambletx(modem->freedv, samples);
  freedv_rawdatatx(modem->freedv, samples, frame);
  samples += freedv_get_n_tx_modem_samples(modem->freedv);
  freedv_rawdatapostambletx(modem->freedv, samples);
}

/* How many samples the next call of receive takes. */
EXPORT int pyrsos_modem_samples_needed(const struct pyrsos_modem *modem) {
  return freedv_nin(modem->freedv);
}

/* 1 when a burst ended and its payload is in PAYLOAD, -1 when one ended and its
   checksum failed, else 0. */
EXPORT int pyrsos_modem_receive(struct pyrsos_modem *modem, const int16_t *samples,
                                uint8_t *payload) {
  uint8_t frame[modem->payload_bytes + CRC_BYTES];
  int size = freedv_rawdatarx(modem->freedv, frame, (short *)samples);
  if (freedv_get_rx_status(modem->freedv) & FREEDV_RX_BIT_ERRORS) return -1;
  if (size == 0) return 0;
  memcpy(payload, frame, modem->payload_bytes);
  return 1;
}

/* The receiver has found the start of a burst and not yet its end. */
EXPORT int pyrsos_modem_in_burst(const struct pyrsos_modem *modem) {
  return (freedv_get_rx_status(modem->freedv) & FREEDV_RX_SYNC) != 0;
}

/* The receiver's estimate of the signal-to-noise ratio in 3 kHz. */
EXPORT float pyrsos_modem_snr_db(const struct pyrsos_modem *modem) {
  int sync;
  float snr;
  freedv_get_modem_stats(modem->freedv, &sync, &snr);
  return snr;
}
