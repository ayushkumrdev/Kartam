//! The speaker volume, exactly: Windows Core Audio on the default output device. The volume
//! keys move it 2 points per press from wherever it is; "set volume to 30" needs a level.

use windows::Win32::{
    Media::Audio::{eConsole, eRender, Endpoints::IAudioEndpointVolume, IMMDeviceEnumerator, MMDeviceEnumerator},
    System::Com::{CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED},
};

use crate::protocol::Outcome;

fn endpoint() -> windows::core::Result<IAudioEndpointVolume> {
    unsafe {
        // Idempotent per thread; S_FALSE when already initialised is fine.
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        devices.GetDefaultAudioEndpoint(eRender, eConsole)?.Activate(CLSCTX_ALL, None)
    }
}

/// Set the level (0-100). A level above zero also unmutes: "volume 30" means "I want to hear it".
pub fn set_volume(level: i64) -> Outcome {
    let level = level.clamp(0, 100);
    let result = endpoint().and_then(|v| unsafe {
        v.SetMasterVolumeLevelScalar(level as f32 / 100.0, std::ptr::null())?;
        v.SetMute(level == 0, std::ptr::null())
    });
    match result {
        Ok(()) => Outcome::ok(),
        Err(e) => {
            log::warn!("set volume: {e}");
            Outcome::fail("couldn't change the volume")
        }
    }
}
