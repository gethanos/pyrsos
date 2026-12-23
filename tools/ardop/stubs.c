// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The parts of the ardopcf program that the library leaves out: its host
// interface, displays, logs and web page. The modem calls them; nothing happens.
// No header is included, since the arguments do not matter.

unsigned char CurrentLevel;
char HostCommands[1] = "";
unsigned int PKTLEDTimer;
int TCPControlSock = -1, TCPDataSock = -1;
int UseSDFT, WG_DevMode, WebGuiNumConnected, WriteTxWav, WriteRxWav;
int intARQDefaultDlyMs = 240;
int _zf_log_global_output_lvl = 6;  // ZF_LOG_NONE

void _zf_log_write() {}
void _zf_log_write_mem() {}
void AddDataToDataToSend() {}
void AddTagToDataAndSendToHost() {}
void DrawAxes() {}
void DrawDecode() {}
void DrawRXFrame() {}
void DrawTXFrame() {}
void DrawTXMode() {}
int InitSound() { return 0; }
const char *PlatformSignalAbbreviation() { return ""; }
void PlatformSleep() {}
void PollReceivedSamples() {}
void ProcessCommandFromHost() {}
void QueueCommandToHost() {}
void SendCommandToHost() {}
void SendtoGUI() {}
void SetLED() {}
void StartTxWav() {}
void TCPHostInit() {}
void TCPHostPoll() {}
void WebguiInit() {}
void WebguiPoll() {}
void ardop_log_session_footer() {}
void ardop_log_session_header() {}
void clearDisplay() {}
void displayCall() {}
void displayState() {}
void mySetPixel() {}
void printtick() {}
void txSleep() {}
void updateDisplay() {}
int wg_send_busy() { return 0; }
int wg_send_fftdata() { return 0; }
int wg_send_hostdatab() { return 0; }
int wg_send_hostdatat() { return 0; }
int wg_send_irsled() { return 0; }
int wg_send_issled() { return 0; }
int wg_send_protocolmode() { return 0; }
int wg_send_quality() { return 0; }
int wg_send_rcall() { return 0; }
int wg_send_rxframet() { return 0; }
int wg_send_state() { return 0; }
int wg_send_txframet() { return 0; }

// The error correction prints some of what it finds. Nothing here may write to
// the standard output of the program that loads the library.
int printf() { return 0; }
int puts() { return 0; }
int __printf_chk() { return 0; }
