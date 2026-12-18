import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import eel.mic as mic  # noqa: E402


class FakeHost:
    def __init__(self, name):
        self._name = name

    def get(self, key, default=None):
        return self._name if key == "name" else default


class FakePA:
    def __init__(self, devices, supported):
        self.devices = devices
        self.hosts = [FakeHost("MME"), FakeHost("Windows WASAPI"),
                      FakeHost("Windows DirectSound")]
        self.supported = supported

    def get_device_count(self):
        return len(self.devices)

    def get_device_info_by_index(self, i):
        return self.devices[i]

    def get_host_api_info_by_index(self, i):
        return self.hosts[i]

    def is_format_supported(self, rate, input_device=None,
                            input_channels=None, input_format=None):
        return (rate, input_device, input_channels) in self.supported


class FakeSpeech:
    def __init__(self, text):
        self.text = text

    def transcribe_samples(self, samples):
        return self.text


class TestMicAdmit(unittest.TestCase):
    def test_denied_transcript_never_reaches_agent(self):
        called = []
        listener = mic.MicListener(
            speech=FakeSpeech("在吗"), respond=lambda t: called.append(t) or "",
            admit=lambda text: False, log=lambda line: None)
        listener._process(None)
        self.assertEqual(called, [])

    def test_allowed_transcript_reaches_agent(self):
        called = []
        listener = mic.MicListener(
            speech=FakeSpeech("鲸鱼娘，在吗"),
            respond=lambda t: called.append(t) or "[[不回]]",
            admit=lambda text: True, log=lambda line: None)
        listener._process(None)
        self.assertEqual(called, ["鲸鱼娘，在吗"])

    def test_admit_exception_fails_closed(self):
        called = []

        def boom(text):
            raise RuntimeError("gate down")

        listener = mic.MicListener(
            speech=FakeSpeech("在吗"), respond=lambda t: called.append(t) or "",
            admit=boom, log=lambda line: None)
        listener._process(None)
        self.assertEqual(called, [])


@unittest.skipIf(mic.pyaudio is None, "pyaudio 未安装")
class TestMicDeviceSelection(unittest.TestCase):
    def test_picks_insta_mme(self):
        devices = [
            {"name": "Microphone (Realtek(R) Audio)",
             "maxInputChannels": 2, "hostApi": 0},
            {"name": "麦克风 (Insta360 Link 2 Pro)",
             "maxInputChannels": 1, "hostApi": 0},
            {"name": "麦克风 (Insta360 Link 2 Pro)",
             "maxInputChannels": 2, "hostApi": 1},
            {"name": "麦克风 (Insta360 Link 2 Pro)",
             "maxInputChannels": 1, "hostApi": 2},
        ]
        supported = {(16000, 1, 1), (48000, 1, 1)}
        pa = FakePA(devices, supported)
        listener = mic.MicListener(speech=None, respond=lambda t: "")
        index, name, host = listener._find_input(pa)
        self.assertEqual(index, 1)
        self.assertIn("Insta360", name)
        self.assertEqual(host, "MME")

    def test_no_matching_device(self):
        pa = FakePA([{"name": "扬声器", "maxInputChannels": 0,
                      "hostApi": 0}], set())
        listener = mic.MicListener(speech=None, respond=lambda t: "")
        with self.assertRaises(RuntimeError):
            listener._find_input(pa)


if __name__ == "__main__":
    unittest.main()
