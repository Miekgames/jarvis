"""3.0 sound effects and ambient sound: made on the screen, quiet, switchable, nothing downloaded."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "frontend" / "src"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_sounds_are_made_here_not_downloaded():
    sounds = _read("lib/sounds.ts")
    assert "createOscillator" in sounds and "createBufferSource" in sounds
    for banned in ("fetch(", "new Audio(", "http://", "https://", ".mp3", ".wav", ".ogg"):
        assert banned not in sounds, banned


def test_every_effect_is_quiet():
    import re
    sounds = _read("lib/sounds.ts")
    # Measured in a browser: these give peaks of about 0.01-0.03 (ORION's voice peaks near 1).
    tones = [float(x) for x in re.findall(r"note\([^;]*?(0\.\d+) \* v", sounds)]
    breaths = [float(x) for x in re.findall(r"whoosh\([^;]*?(0\.\d+) \* v", sounds)]
    assert tones and max(tones) <= 0.06
    assert breaths and max(breaths) <= 0.3                # filtered noise comes out ~10x quieter than its gain
    level = float(re.search(r"AMBIENT_LEVEL = (0\.\d+)", sounds).group(1))
    assert level <= 0.012                                 # under the effects


def test_the_bed_steps_aside_and_sleeps():
    fx = _read("components/SoundFX.tsx")
    assert "duckAmbient(listening)" in fx
    assert "!state.sleeping" in fx and "!document.hidden" in fx
    assert "if (!settings.effects" in _read("lib/sounds.ts")


def test_the_switches_are_real_and_per_screen():
    panel = _read("components/panels/VoicePanel.tsx")
    assert "<SoundControls />" in panel
    assert "Sound effects on this screen" in panel and "Ambient sound on this screen" in panel
    assert "localStorage" in _read("lib/sounds.ts")
    assert "<SoundFX />" in _read("App.tsx")
