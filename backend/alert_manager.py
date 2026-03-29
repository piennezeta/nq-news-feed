"""
Alert manager: sound alerts (winsound) + desktop notifications (plyer).
WAV files are generated at startup via numpy + wave stdlib — no external audio files needed.
"""
import logging
import math
import struct
import threading
import wave
from pathlib import Path

import config

logger = logging.getLogger(__name__)

# Track guids already alerted this session to avoid duplicates
_alerted_guids: set[str] = set()


def generate_wav(path: Path, frequency: float, duration: float, amplitude: float = 0.7):
    """Generate a simple sine wave WAV file."""
    sample_rate = 44100
    num_samples = int(sample_rate * duration)
    try:
        import numpy as np
        t = np.linspace(0, duration, num_samples, endpoint=False)
        wave_data = (amplitude * np.sin(2 * math.pi * frequency * t) * 32767).astype(np.int16)
        samples = wave_data.tobytes()
    except ImportError:
        # Fallback without numpy
        samples = b""
        for i in range(num_samples):
            t = i / sample_rate
            val = amplitude * math.sin(2 * math.pi * frequency * t)
            sample = int(val * 32767)
            samples += struct.pack("<h", max(-32768, min(32767, sample)))

    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples)


def initialize():
    """Generate WAV files if they don't exist."""
    if not config.DISABLE_SOUNDS:
        if not config.SOUND_HIGH.exists():
            generate_wav(config.SOUND_HIGH, frequency=880.0, duration=1.2, amplitude=0.9)
            logger.info("Generated alert_high.wav")
        if not config.SOUND_MEDIUM.exists():
            generate_wav(config.SOUND_MEDIUM, frequency=440.0, duration=0.6, amplitude=0.6)
            logger.info("Generated alert_medium.wav")


def play_sound(impact: str):
    """Play sound alert in a daemon thread (non-blocking)."""
    if config.DISABLE_SOUNDS:
        return

    sound_file = None
    if impact == "HIGH" and config.SOUND_HIGH.exists():
        sound_file = config.SOUND_HIGH
    elif impact == "MEDIUM" and config.SOUND_MEDIUM.exists():
        sound_file = config.SOUND_MEDIUM

    if not sound_file:
        return

    def _play():
        try:
            import winsound
            winsound.PlaySound(str(sound_file), winsound.SND_FILENAME)
        except ImportError:
            # Non-Windows fallback: try playsound or just skip
            try:
                import subprocess
                subprocess.Popen(["powershell", "-c",
                    f'(New-Object Media.SoundPlayer "{sound_file}").PlaySync()'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
        except Exception as e:
            logger.debug("Sound play error: %s", e)

    threading.Thread(target=_play, daemon=True).start()


def send_notification(title: str, message: str, impact: str):
    """Send a desktop notification."""
    if config.DISABLE_NOTIFICATIONS:
        return

    def _notify():
        try:
            from plyer import notification
            app_name = "NQ News Feed"
            # Truncate to avoid OS notification limits
            msg = message[:200] if message else title[:100]
            notification.notify(
                title=f"[{impact}] {title[:60]}",
                message=msg,
                app_name=app_name,
                timeout=8,
            )
        except Exception as e:
            logger.debug("Notification error: %s", e)

    threading.Thread(target=_notify, daemon=True).start()


def trigger_alert(guid: str, title: str, impact: str, direction: str | None, explanation: str | None):
    """
    Main entry point: trigger sound + notification for a news item.
    Deduplicates within session — same guid will not alert twice.
    """
    if guid in _alerted_guids:
        return

    if impact not in ("HIGH", "MEDIUM"):
        _alerted_guids.add(guid)
        return

    _alerted_guids.add(guid)

    # Limit session cache size
    if len(_alerted_guids) > 5000:
        # Remove oldest entries (set doesn't maintain order, just clear half)
        entries = list(_alerted_guids)
        _alerted_guids.clear()
        _alerted_guids.update(entries[-2500:])

    play_sound(impact)

    if impact == "HIGH":
        dir_str = f" [{direction}]" if direction else ""
        exp_str = f" — {explanation}" if explanation else ""
        message = f"{dir_str}{exp_str}".strip(" —")
        send_notification(title, message, impact)
    elif impact == "MEDIUM":
        send_notification(title, "", impact)
