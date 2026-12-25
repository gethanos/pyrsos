/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* In place of codec2's file of this name. Its voice modes send a line of text in
   varicode beside the speech; the data modes have none, and only what codec2's
   other files need in order to compile is here. */

#ifndef VARICODE_H
#define VARICODE_H

#define VARICODE_MAX_BITS 12 /* codec2 checks it */

struct VARICODE_DEC {
  int code_num;
};

int varicode_encode(short bits[], char text[], int max_bits, int size, int code_num);
int varicode_decode(struct VARICODE_DEC *state, char text[], short bits[], int max_text,
                    int size);
void varicode_decode_init(struct VARICODE_DEC *state, int code_num);
void varicode_set_code_num(struct VARICODE_DEC *state, int code_num);

#endif
