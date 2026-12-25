import hashlib
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('nativebridge', Path(__file__).resolve().parents[1]/'scripts/prepare-nativebridge.py')
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class NativeBridgeImage(unittest.TestCase):
    def image(self, root, corrupt=False):
        # One unrelated partition plus two noncontiguous system extents.
        partitions = (struct.pack('<36sIIII', b'vendor', 0, 0, 0, 0) +
                      struct.pack('<36sIIII', b'system', 0, 0, 2, 0))
        extents = struct.pack('<QIQI', 1, 0, 64, 0) + struct.pack('<QIQI', 1, 0, 68, 0)
        tables = partitions + extents
        header = bytearray(128)
        struct.pack_into('<IHHI', header, 0, 0x414c5030, 10, 0, 128)
        struct.pack_into('<I', header, 44, len(tables))
        header[48:80] = hashlib.sha256(tables).digest()
        struct.pack_into('<III', header, 80, 0, 2, 52)
        struct.pack_into('<III', header, 92, len(partitions), 2, 24)
        header[12:44] = hashlib.sha256(header).digest()
        image = root/'super.img'
        with image.open('wb') as f:
            f.seek(4096*512+12288); f.write(header)
            f.write(tables[:-1] + bytes([tables[-1] ^ 1]) if corrupt else tables)
            f.seek(4096*512+64*512); f.write(b'a'*512)
            f.seek(4096*512+68*512); f.write(b'b'*512)
        return image

    def test_extracts_system_extents_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); output=root/'system.ext4'
            bridge.extract_system(self.image(root), output)
            self.assertEqual(output.read_bytes(), b'a'*512+b'b'*512)

    def test_rejects_corrupt_metadata_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); output=root/'system.ext4'
            with self.assertRaisesRegex(ValueError, 'table checksum'):
                bridge.extract_system(self.image(root, corrupt=True), output)
            self.assertFalse(output.exists())
