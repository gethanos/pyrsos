// SPDX-License-Identifier: AGPL-3.0-or-later
//! `pyrsos-codec`: the Pyrsos v1 frame codec in Rust (T0.4).
//!
//! Written from the specification, not from the Python reference
//! implementation, as the second of the two independent codecs that every golden
//! vector must pass before the wire format is frozen for interoperability.
//!
//! - [`frame`]: envelopes, every frame body, decoding with the validation order
//!   of spec 5.4, and encoding;
//! - [`crc32c`]: the frame check of spec 4.3;
//! - [`callsign`]: wire callsigns and their ordering, spec 4.1;
//! - [`window`]: the anti-replay window, spec 4.4;
//! - [`im`]: Pyrsos-IM records, spec 10.2.

pub mod callsign;
pub mod crc32c;
pub mod frame;
pub mod im;
pub mod window;

pub use frame::{decode, encode, Action, Body, Context, DecodeError, EncodeError, Frame, Header};
