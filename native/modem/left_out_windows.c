/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Functions of codec2 that belong to modes the library does not have. The functions that
   call them are removed from it, and the linker for Windows wants the names all the
   same (decision 0151). None is ever called. */

#ifdef _WIN32
#include <stdlib.h>

#define LEFT_OUT(name) \
  void name(void) { abort(); }

LEFT_OUT(codec2_700c_eq)
LEFT_OUT(codec2_bits_per_frame)
LEFT_OUT(codec2_create)
LEFT_OUT(codec2_decode)
LEFT_OUT(codec2_samples_per_frame)
LEFT_OUT(cohpsk_clip)
LEFT_OUT(cohpsk_create)
LEFT_OUT(cohpsk_demod)
LEFT_OUT(cohpsk_error_pattern_size)
LEFT_OUT(cohpsk_get_demod_stats)
LEFT_OUT(cohpsk_get_rx_bits_lower)
LEFT_OUT(cohpsk_get_rx_bits_upper)
LEFT_OUT(cohpsk_get_test_bits)
LEFT_OUT(cohpsk_mod)
LEFT_OUT(cohpsk_put_test_bits)
LEFT_OUT(fdmdv_8_to_16)
LEFT_OUT(varicode_set_code_num)
#endif
