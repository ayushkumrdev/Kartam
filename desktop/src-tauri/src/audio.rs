//! Microphone capture: default input device → 16 kHz mono 16-bit PCM, streamed in ~20 ms
//! chunks while the user speaks. (Opus encoding and Silero VAD come next; PCM keeps the first
//! version simple and is only ~32 KB/s.)

use std::{sync::mpsc as std_mpsc, thread};

use anyhow::{anyhow, Result};
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{SampleFormat, StreamConfig};
use tokio::sync::mpsc::UnboundedSender;

pub const SAMPLE_RATE: u32 = 16_000;
const CHUNK_SAMPLES: usize = 320; // 20 ms at 16 kHz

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
                let bytes: Vec<u8> = self.out.drain(..).flat_map(i16::to_le_bytes).collect();
                let _ = sink.send(bytes);
            }
        }
    }
}

pub fn start(sink: UnboundedSender<Vec<u8>>) -> Result<Recording> {
    let (stop_tx, stop_rx) = std_mpsc::channel::<()>();
    let (ready_tx, ready_rx) = std_mpsc::channel::<Result<()>>();

    // cpal streams are not Send on every platform, so the stream lives on its own thread.
    thread::Builder::new().name("sangam-mic".into()).spawn(move || {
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
