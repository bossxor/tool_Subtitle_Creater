"""Imported SAMI timing must survive standard HTML attribute quoting."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.converters import convert_smi_file, parse_smi


class SamiSyncTests(unittest.TestCase):
    def test_mixed_quoting_preserves_each_cue_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.smi"
            source = """<SAMI><BODY>
<SYNC Start=100><P>하나
<SYNC START = '1200'><P>둘
<SYNC Start="2400"><P>&nbsp;
</BODY></SAMI>"""
            path.write_bytes(source.encode("cp949"))
            self.assertEqual([(c.start, c.end, c.text) for c in parse_smi(path)],
                             [(0.1, 1.2, "하나"), (1.2, 2.4, "둘")])
            [target] = convert_smi_file(path, path.parent, ["srt"])
            self.assertIn("00:00:01,200 --> 00:00:02,400", target.read_text("utf-8-sig"))
            self.assertEqual(path.read_bytes(), source.encode("cp949"))
