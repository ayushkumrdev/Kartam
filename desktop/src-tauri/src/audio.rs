//! Microphone capture: default input device → 16 kHz mono 16-bit PCM, streamed in ~20 ms
//! chunks while the user speaks, with end-of-speech detection so the user never has to press
//! a key to say "I'm done". (Silero VAD can replace the energy detector later.)

use std::{sync::mpsc as std_mpsc, thread};

use anyhow::{anyhow, Result};
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{SampleFormat, StreamConfig};
use tokio::sync::mpsc::UnboundedSender;

pub const SAMPLE_RATE: u32 = 16_000;
const CHUNK_SAMPLES: usize = 320; // 20 ms at 16 kHz

/// Why listening ended on its own.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Endpoint {
    /// The user spoke, then paused long enough.
    SpeechEnded,
    /// Nothing was said: send nothing (the recogniser would invent words from noise).
    NoSpeech,
    /// Talked for the maximum length.
    TooLong,
}

const FRAME_MS: u32 = 20;
const SPEECH_START_FRAMES: u32 = 6; // 120 ms of voice before we believe it is speech
const END_SILENCE_FRAMES: u32 = 45; // 900 ms pause ends the turn (Hindi speakers pause a lot)
const MAX_FRAMES: u32 = 20_000 / FRAME_MS; // 20 s

/// Energy-based endpointing with an adaptive noise floor. Simple, but enough to end a turn
/// after the user stops talking.
pub struct Endpointer {
    frames: u32,
    floor: f32,
    voiced: u32,
    silence_run: u32,
    started: bool,
    no_speech_frames: u32,
}

impl Endpointer {
    pub fn new(no_speech_ms: u32) -> Self {
        Self {
            frames: 0,
            floor: 0.0,
            voiced: 0,
            silence_run: 0,
            started: false,
            no_speech_frames: no_speech_ms / FRAME_MS,
        }
    }

    /// Feed one ~20 ms frame; returns Some once the turn is over.
    pub fn feed(&mut self, frame: &[i16]) -> Option<Endpoint> {
        if frame.is_empty() {
            return None;
        }
        let energy: f32 = frame.iter().map(|&s| (s as f32) * (s as f32)).sum::<f32>();
        let rms = (energy / frame.len() as f32).sqrt();
        self.frames += 1;
        if self.frames == 1 {
            self.floor = rms;
        }
        let threshold = (self.floor * 3.0).max(400.0);
        if rms > threshold {
            self.voiced += 1;
            self.silence_run = 0;
            if self.voiced >= SPEECH_START_FRAMES {
                self.started = true;
            }
        } else {
            self.silence_run += 1;
            // Track the room's noise: fall fast, rise slowly, only while nobody talks.
            if rms < self.floor {
                self.floor = rms;
            } else {
                self.floor += (rms - self.floor) * 0.01;
            }
            self.floor = self.floor.min(3000.0);
            if !self.started && self.silence_run > 10 {
                self.voiced = 0; // a click or a cough, not speech
            }
        }
        if self.started && self.silence_run >= END_SILENCE_FRAMES {
            Some(Endpoint::SpeechEnded)
        } else if !self.started && self.frames >= self.no_speech_frames {
            Some(Endpoint::NoSpeech)
        } else if self.frames >= MAX_FRAMES {
            Some(Endpoint::TooLong)
        } else {
            None
        }
    }
}

type OnEnd = Box<dyn FnOnce(Endpoint) + Send + 'static>;

/// A running recording. Dropping it stops the microphone.
pub struct Recording {
    stop: Option<std_mpsc::Sender<()>>,
}

impl Drop for Recording {
    fn drop(&mut self) {
        if let Some(tx) = self.stop.take() {
            let _ = tx.send(());
        }
    }
}

struct Resampler {
    channels: usize,
    step: f64, // input frames per output frame
    pos: f64,
    prev: f32,
    out: Vec<i16>,
    vad: Endpointer,
    on_end: Option<OnEnd>,
}

impl Resampler {
    fn push(&mut self, data: &[f32], sink: &UnboundedSender<Vec<u8>>) {
        for frame in data.chunks(self.channels) {
            let mono = frame.iter().sum::<f32>() / self.channels as f32;
            // Linear interpolation between the previous and current input frame.
            while self.pos < 1.0 {
                let s = self.prev + (mono - self.prev) * self.pos as f32;
                self.out.push((s.clamp(-1.0, 1.0) * i16::MAX as f32) as i16);
                self.pos += self.step;
            }
            self.pos -= 1.0;
            self.prev = mono;
            if self.out.len() >= CHUNK_SAMPLES {
                if let Some(end) = self.vad.feed(&self.out) {
                    if let Some(f) = self.on_end.take() {
                        f(end);
                    }
                }
                let bytes: Vec<u8> = self.out.drain(..).flat_map(i16::to_le_bytes).collect();
                let _ = sink.send(bytes);
            }
        }
    }
}

/// Start the microphone. `on_end` runs once (on the audio thread: keep it quick) when the
/// user stops talking, says nothing for `no_speech_ms`, or talks for 20 s.
pub fn start(
    sink: UnboundedSender<Vec<u8>>,
    no_speech_ms: u32,
    on_end: impl FnOnce(Endpoint) + Send + 'static,
) -> Result<Recording> {
    let on_end: OnEnd = Box::new(on_end);
    let (stop_tx, stop_rx) = std_mpsc::channel::<()>();
    let (ready_tx, ready_rx) = std_mpsc::channel::<Result<()>>();

    // cpal streams are not Send on every platform, so the stream lives on its own thread.
    thread::Builder::new().name("kartam-mic".into()).spawn(move || {
        let run = || -> Result<cpal::Stream> {
            let device = cpal::default_host()
                .default_input_device()
                .ok_or_else(|| anyhow!("no microphone found"))?;
            let supported = device.default_input_config()?;
            let format = supported.sample_format();
            let config: StreamConfig = supported.into();
            let mut rs = Resampler {
                channels: config.channels as usize,
                step: config.sample_rate.0 as f64 / SAMPLE_RATE as f64,
                pos: 0.0,
                prev: 0.0,
                out: Vec::with_capacity(CHUNK_SAMPLES * 2),
                vad: Endpointer::new(no_speech_ms),
                on_end: Some(on_end),
            };
            let err = |e| log::warn!("mic stream error: {e}");
            let stream = match format {
                SampleFormat::F32 => device.build_input_stream(
                    &config,
                    move |d: &[f32], _| rs.push(d, &sink),
                    err,
                    None,
                )?,
                SampleFormat::I16 => device.build_input_stream(
                    &config,
                    move |d: &[i16], _| {
                        let f: Vec<f32> = d.iter().map(|&s| s as f32 / i16::MAX as f32).collect();
                        rs.push(&f, &sink)
                    },
                    err,
                    None,
                )?,
                SampleFormat::U16 => device.build_input_stream(
                    &config,
                    move |d: &[u16], _| {
                        let f: Vec<f32> =
                            d.iter().map(|&s| (s as f32 - 32768.0) / 32768.0).collect();
                        rs.push(&f, &sink)
                    },
                    err,
                    None,
                )?,
                other => return Err(anyhow!("unsupported microphone format {other:?}")),
            };
            stream.play()?;
            Ok(stream)
        };
        match run() {
            Ok(stream) => {
                let _ = ready_tx.send(Ok(()));
                let _ = stop_rx.recv(); // block until stopped
                drop(stream);
            }
            Err(e) => {
                let _ = ready_tx.send(Err(e));
            }
        }
    })?;

    ready_rx.recv().map_err(|_| anyhow!("microphone thread died"))??;
    Ok(Recording { stop: Some(stop_tx) })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frames(level: i16, n: usize) -> Vec<Vec<i16>> {
        (0..n).map(|i| vec![if i % 2 == 0 { level } else { -level }; CHUNK_SAMPLES]).collect()
    }

    fn run(vad: &mut Endpointer, input: Vec<Vec<i16>>) -> Option<Endpoint> {
        input.iter().find_map(|f| vad.feed(f))
    }

    #[test]
    fn speech_then_pause_ends_the_turn() {
        let mut vad = Endpointer::new(5000);
        assert_eq!(run(&mut vad, frames(50, 25)), None); // quiet room
        assert_eq!(run(&mut vad, frames(4000, 50)), None); // a second of speech
        let pause = frames(50, 60);
        let at = pause.iter().position(|f| vad.feed(f).is_some()).expect("should end");
        assert!((40..=46).contains(&at), "ended after {at} silent frames");
    }

    #[test]
    fn silence_is_no_speech_not_a_turn() {
        let mut vad = Endpointer::new(1000);
        assert_eq!(run(&mut vad, frames(50, 100)), Some(Endpoint::NoSpeech));
    }

    #[test]
    fn a_single_click_is_not_speech() {
        let mut vad = Endpointer::new(1000);
        let mut input = frames(50, 10);
        input.extend(frames(6000, 2));
        input.extend(frames(50, 100));
        assert_eq!(run(&mut vad, input), Some(Endpoint::NoSpeech));
    }
}
