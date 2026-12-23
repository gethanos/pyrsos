// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The ARDOP modem of ardopcf as a library: frames to samples and samples to
// frames. This file takes the place of ardopcf's sound card, radio, host and web
// layers, none of which is compiled in, so the library has no way to reach a
// device, a network or a radio. KeyPTT() below does nothing.
//
// The modem keeps its state in global variables, so a loaded copy is one modem.
// Time is counted from the samples it is given, never read from a clock.

#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#include "common/ARDOPC.h"

#define API __attribute__((visibility("default")))
#define FRAME_TYPE 0x40  // 4PSK.200.100; 0x41 is its twin
#define MAX_BYTES 64      // of data in it
#define MAX_RESULTS 16
#define RATE_PER_MS 12
#define START_MS 1000000  // the modem takes 0 for "never"

typedef struct {
	int ok;           // every part of the frame passed its checksum
	int length;       // bytes in data
	int quality;      // the modem's own figure, 0 to 100
	long long heard;  // samples heard since the opening
	unsigned char data[MAX_BYTES];
} pyrsos_ardop_result;

// ---- ardopcf's globals and functions used here, which no header declares

extern int frameLen, intLastRcvdFrameQuality, dttLastGoodFrameTypeDecode;
extern int LeaderLength, TrailerLength, Number;
extern unsigned int intHoldMs;
extern BOOL blnBusyStatus;
void ResetMemoryARQ();
void ClearBusy();
int init_rs(int *lengths, int count);
void AddTrailer();
void InitializeConnection();
void setProtocolMode(char *mode);
int EncodePSKData(UCHAR type, UCHAR *data, int length, unsigned char *encoded);
void ModPSKDataAndPlay(int type, unsigned char *encoded, int length, int leader);
void ProcessNewSamples(short *samples, int count);

// ---- state

static long long heard;   // since the library was loaded, so that time never goes back
static long long opened;  // heard, when it was opened
static pyrsos_ardop_result results[MAX_RESULTS];
static int first_result, result_count;

static short *sink;  // where the burst being made goes; NULL while receiving
static int sink_size, sink_count, sink_overflow;

// ---- the library

API int pyrsos_ardop_version(void) { return 1; }

API void pyrsos_ardop_open(int leader_ms, int trailer_ms, int hold_ms) {
	static int rs_lengths[] = {2, 4, 8, 16, 32, 36, 50, 64};  // as ardopcf's platform_main()
	static bool ready;
	if (!ready)
		init_rs(rs_lengths, 8);
	ready = true;
	opened = heard;
	first_result = result_count = 0;
	LeaderLength = leader_ms;
	TrailerLength = trailer_ms;
	intHoldMs = hold_ms;
	setProtocolMode("FEC");
	SetARDOPProtocolState(DISC);
	InitializeConnection();
	ResetMemoryARQ();
	ClearBusy();
	blnBusyStatus = FALSE;
	StartCapture();
}

// The samples (12,000 a second) of one burst, or a negative number.
API int pyrsos_ardop_modulate(const unsigned char *data, int length, short *out, int size) {
	static unsigned char copy[MAX_BYTES], encoded[4096];
	int count;
	if (length < 1 || length > MAX_BYTES)
		return -1;
	memcpy(copy, data, length);
	count = EncodePSKData(FRAME_TYPE, copy, length, encoded);
	if (count <= 0)
		return -2;
	sink = out;
	sink_size = size;
	sink_count = sink_overflow = 0;
	ModPSKDataAndPlay(FRAME_TYPE, encoded, count, LeaderLength);
	sink = NULL;
	return sink_overflow ? -3 : sink_count;
}

// The next samples heard, 12,000 a second. At most 1,200 at a time.
API void pyrsos_ardop_hear(const short *samples, int count) {
	static short copy[1200];
	if (count < 1 || count > 1200)
		return;
	memcpy(copy, samples, count * sizeof(short));
	heard += count;
	// For 20 s after a frame the modem would listen only near that frame's frequency,
	// and miss stations whose radios differ by 10 Hz or more. Always search it all.
	dttLastGoodFrameTypeDecode = getTicks() - 20001;
	ProcessNewSamples(copy, count);
}

// Takes the oldest result not taken yet; returns 0 if there is none.
API int pyrsos_ardop_result_next(pyrsos_ardop_result *result) {
	if (result_count == 0)
		return 0;
	*result = results[first_result];
	first_result = (first_result + 1) % MAX_RESULTS;
	result_count--;
	return 1;
}

API int pyrsos_ardop_busy(void) { return blnBusyStatus != 0; }

// The frame type is known and its data is being received.
API int pyrsos_ardop_in_frame(void) { return State == AcquireFrame; }

// ---- what the modem calls

// In place of the function of FEC.c. It would hide a frame that repeats the last
// one, and keep the good parts of a failed frame for the next one of its type.
void ProcessRcvdFECDataFrame(int type, UCHAR *data, BOOL ok) {
	pyrsos_ardop_result *r;
	if ((type & ~1) != FRAME_TYPE) {  // another frame type of ARDOP: not used here
		ResetMemoryARQ();
		return;
	}
	if (result_count == MAX_RESULTS) {
		first_result = (first_result + 1) % MAX_RESULTS;
		result_count--;
	}
	r = &results[(first_result + result_count++) % MAX_RESULTS];
	r->ok = ok != 0;
	r->quality = intLastRcvdFrameQuality;
	r->heard = heard - opened;
	r->length = ok && frameLen <= MAX_BYTES ? frameLen : 0;
	memcpy(r->data, data, r->length);
	ResetMemoryARQ();
}

unsigned int getTicks() { return START_MS + heard / RATE_PER_MS; }

static unsigned short tx_buffer[SendSize + 1];

unsigned short *SoundInit() { return tx_buffer; }

unsigned short *SendtoCard(unsigned short *samples, int count) {
	if (sink != NULL) {
		if (sink_count + count > sink_size)
			sink_overflow = 1;
		else {
			memcpy(sink + sink_count, samples, count * sizeof(short));
			sink_count += count;
		}
	}
	return tx_buffer;
}

void SoundFlush() {
	AddTrailer();
	SendtoCard(tx_buffer, Number);
	Number = 0;
}

BOOL KeyPTT(BOOL on) { return TRUE; }
void StopCapture() {}
void StartCapture() {
	DiscardOldSamples();
	ClearAllMixedSamples();
	State = SearchingForLeader;
}
