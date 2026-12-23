# Copyright 2016 Google Inc. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import os
import shutil
import struct
import tempfile
import unittest
import uuid
from io import BytesIO

from openbrush.tilt import (
  BadTilt, ControlPointColors, Sketch, SymmetryMirror, SymmetryTable, Tilt)


@contextlib.contextmanager
def copy_of_tilt(tilt_file=os.path.join('data', 'sketch1.tilt'), as_filename=False):
  """Returns a mutate-able copy of tilt_file, and removes it when done."""
  base = os.path.abspath(os.path.dirname(__file__))
  full_filename = os.path.join(base, tilt_file)
  with tempfile.TemporaryDirectory() as tmp_dir:
    tmp_filename = os.path.join(tmp_dir, os.path.basename(full_filename))
    shutil.copy(src=full_filename, dst=tmp_filename)
    if as_filename:
      yield tmp_filename
    else:
      yield Tilt(tmp_filename)


def as_float32(f):
  import struct
  return struct.unpack('f', struct.pack('f', f))[0]


class TestTiltMutations(unittest.TestCase):
  def test_as_directory(self):
    # Test Tilt.as_directory
    with copy_of_tilt(as_filename=True) as tilt_filename:
      with Tilt.as_directory(tilt_filename):
        self.assertTrue(os.path.isdir(tilt_filename))
        self.assertTrue(os.path.exists(os.path.join(tilt_filename, 'metadata.json')))

  def test_can_mutate_metadata(self):
    import uuid
    random_guid = str(uuid.uuid4())
    with copy_of_tilt() as tilt:
      with tilt.mutable_metadata() as dct:
        # Check that they are different references
        dct['EnvironmentPreset'] = random_guid
        self.assertNotEqual(
          tilt.metadata['EnvironmentPreset'], dct['EnvironmentPreset'])
      # Check that it's copied back on exit from mutable_metadata
      self.assertEqual(tilt.metadata['EnvironmentPreset'], random_guid)
      # Check that the mutations persist
      tilt2 = Tilt(tilt.filename)
      self.assertEqual(tilt2.metadata['EnvironmentPreset'], random_guid)

  def test_can_del_sketch(self):
    # Test that "del tilt.sketch" forces it to re-load from disk
    with copy_of_tilt() as tilt:
      stroke = tilt.sketch.strokes[0]
      del tilt.sketch
      stroke2 = tilt.sketch.strokes[0]
      assert stroke is not stroke2
    
  def test_mutate_control_point(self):
    # Test that control point mutations are saved
    with copy_of_tilt() as tilt:
      stroke = tilt.sketch.strokes[0]
      new_y = as_float32(stroke.controlpoints[0].position[1] + 3)
      stroke.controlpoints[0].position[1] = new_y
      tilt.write_sketch()
      del tilt.sketch
      self.assertEqual(tilt.sketch.strokes[0].controlpoints[0].position[1], new_y)

  def test_stroke_extension(self):
    # Test that control point extensions can be added and removed
    with copy_of_tilt() as tilt:
      stroke = tilt.sketch.strokes[0]
      # This sketch was made before stroke scale was a thing
      self.assertEqual(stroke.flags, 0)
      self.assertRaises(AttributeError, (lambda: stroke.scale))
      # Test adding some extension data
      stroke.scale = 1.25
      self.assertEqual(stroke.scale, 1.25)
      # Test removing extension data
      del stroke.flags
      self.assertRaises(AttributeError, (lambda: stroke.flags))
      # Test that the changes survive a save+load
      tilt.write_sketch()
      stroke2 = Tilt(tilt.filename).sketch.strokes[0]
      self.assertEqual(stroke2.scale, 1.25)
      self.assertRaises(AttributeError, (lambda: stroke2.flags))


# These build data.sketch by hand, following WriteMemory() in Open Brush's SketchWriter.cs,
# so that they don't depend on the code being tested.

MIRROR_GUID = uuid.UUID('00112233-4455-6677-8899-aabbccddeeff')
CONTROL_POINT = struct.pack('<7f', 1, 2, 3, 0, 0, 0, 1) + struct.pack('<fI', 0.5, 1234)


def make_stroke(mask, extensions, num_cp=3):
  return (struct.pack('<i4ffII', 0, 1, 0, 0, 1, 0.25, mask, 0x3) + extensions +
          struct.pack('<i', num_cp) + CONTROL_POINT * num_cp)


def make_sketch(strokes, trailer=b''):
  return struct.pack('<IiiIi', 0xc576a5cd, 5, 0, 0, len(strokes)) + b''.join(strokes) + trailer


def make_settings(version=6):
  xf = struct.pack('<8f', 1, 2, 3, 0, 0, 0, 1, 2)
  data = struct.pack('<8i5f', version, 1, 2, 3, 4, 5, 6, 7, 1, 1, 1, 0, 0) + xf
  data += struct.pack('<3f', 0, 0, 0) + struct.pack('<i', 3) + b'abc' + struct.pack('<i', 2) + xf * 2
  if version >= 2:
    data += xf + struct.pack('<i', 1)
  if version >= 3:
    data += struct.pack('<iff', 8, 30, .5)
  if version >= 4:
    data += struct.pack('<4if', 19, 2, 3, 4, 1)
  if version >= 5:
    data += struct.pack('<3iff', 0, 5, 8, .5, 27)
  if version >= 6:
    data += struct.pack('<ifi', 4, 2, 9)
  return data


def make_table(version=3):
  settings = make_settings()
  return (struct.pack('<Iii', 0x53594d54, version, 1) + MIRROR_GUID.bytes_le +
          struct.pack('<I', len(settings)) + settings + struct.pack('<iII', 1, 1, 1))


COLORS_BLOB = struct.pack('<Ii', 1, 3) + b'\x05' + bytes([10, 20, 30, 255, 40, 50, 60, 128])
FULL_STROKE = make_stroke(
  0x1007f,
  struct.pack('<IfIiIIi', 2, 1.5, 7, -5, 2, 1, 3) + struct.pack('<I', len(COLORS_BLOB)) + COLORS_BLOB)


def round_trip(sketch):
  out = BytesIO()
  sketch.write(out)
  return out.getvalue()


class TestSketchFormat(unittest.TestCase):
  def test_all_extensions(self):
    data = make_sketch([FULL_STROKE], make_table())
    sketch = Sketch(BytesIO(data))
    stroke, = sketch.strokes
    self.assertEqual(
      (stroke.flags, stroke.scale, stroke.group, stroke.seed, stroke.layer,
       stroke.symmetry_group, stroke.symmetry_pointer_index),
      (2, 1.5, 7, -5, 2, 1, 3))
    self.assertEqual(stroke.control_point_colors.mode, ControlPointColors.REPLACE)
    self.assertEqual(stroke.control_point_colors.colors,
                     [(10, 20, 30, 255), None, (40, 50, 60, 128)])
    self.assertEqual(len(stroke.controlpoints), 3)
    self.assertEqual(stroke.get_cp_extension(stroke.controlpoints[2], 'timestamp'), 1234)
    self.assertEqual(sketch.symmetry.get_mirror(stroke).guid, MIRROR_GUID)
    self.assertEqual(sketch.symmetry.active_mirror, 1)
    self.assertEqual(sketch.trailing_data, b'')
    self.assertEqual(round_trip(sketch), data)

  def test_add_and_remove_extensions(self):
    sketch = Sketch(BytesIO(make_sketch([make_stroke(0x9, struct.pack('<Ii', 0, 1))])))
    stroke = sketch.strokes[0]
    stroke.layer = 4
    stroke.control_point_colors = ControlPointColors(
      ControlPointColors.ADD, [None] * 8 + [(1, 2, 3, 4)])
    stroke2 = Sketch(BytesIO(round_trip(sketch))).strokes[0]
    self.assertEqual((stroke2.seed, stroke2.layer), (1, 4))
    self.assertEqual(stroke2.control_point_colors.colors, [None] * 8 + [(1, 2, 3, 4)])
    self.assertEqual(len(stroke2.controlpoints), 3)
    del stroke2.control_point_colors
    self.assertFalse(stroke2.has_stroke_extension('control_point_colors'))

  def test_clone_does_not_share_colors(self):
    stroke = Sketch(BytesIO(make_sketch([FULL_STROKE]))).strokes[0]
    stroke.clone().control_point_colors.colors[0] = None
    self.assertEqual(stroke.control_point_colors.colors[0], (10, 20, 30, 255))

  def test_unknown_data_is_preserved(self):
    strokes = [
      # An unknown single-word extension, and an unknown length-prefixed one
      make_stroke(0x20081, struct.pack('<III', 1, 99, 5) + b'hello'),
      # Colors in some other format
      make_stroke(0x10001, struct.pack('<II', 0, 9) + b'something'),
    ]
    data = make_sketch(strokes, make_table(version=99))
    sketch = Sketch(BytesIO(data))
    self.assertEqual(sketch.strokes[0].get_stroke_extension('stroke_ext_7'), 99)
    self.assertEqual(sketch.strokes[0].get_stroke_extension('stroke_ext_17'), b'hello')
    self.assertEqual(sketch.strokes[1].control_point_colors, b'something')
    self.assertIsNone(sketch.symmetry)
    self.assertEqual(sketch.trailing_data, make_table(version=99))
    self.assertEqual(round_trip(sketch), data)

  def test_no_limit_on_control_points(self):
    data = make_sketch([make_stroke(0x1, struct.pack('<I', 0), num_cp=10001)])
    self.assertEqual(len(Sketch(BytesIO(data)).strokes[0].controlpoints), 10001)

  def test_truncated(self):
    data = make_sketch([FULL_STROKE])
    for size in range(len(data)):
      self.assertRaises(BadTilt, Sketch, BytesIO(data[:size]))

  def test_symmetry_settings(self):
    settings = SymmetryMirror(MIRROR_GUID, make_settings()).decode_settings()
    self.assertEqual(settings['Mode'], 1)
    self.assertEqual(settings['ScriptName'], 'abc')
    self.assertEqual(settings['PointerTransforms'], [[[1, 2, 3], [0, 0, 0, 1], 2]] * 2)
    self.assertIs(settings['TransformEachAfter'], True)
    self.assertEqual(settings['SpaceGroupRepeats'], [2, 3, 4])
    self.assertEqual(settings['PenroseTiles'], 9)
    old = SymmetryMirror(MIRROR_GUID, make_settings(version=1)).decode_settings()
    self.assertNotIn('TransformEach', old)
    self.assertRaises(BadTilt, SymmetryMirror(MIRROR_GUID, b'').decode_settings)

  def test_add_symmetry_table_to_file(self):
    with copy_of_tilt() as tilt:
      self.assertIsNone(tilt.sketch.symmetry)
      stroke = tilt.sketch.strokes[0]
      stroke.symmetry_group = 1
      stroke.symmetry_pointer_index = 0
      tilt.sketch.symmetry = SymmetryTable([SymmetryMirror(MIRROR_GUID, make_settings())], [1])
      tilt.write_sketch()
      sketch = Tilt(tilt.filename).sketch
      self.assertEqual(sketch.symmetry.get_mirror(sketch.strokes[0]).guid, MIRROR_GUID)
      self.assertIsNone(sketch.symmetry.get_mirror(sketch.strokes[1]))

  def test_embedded_files_survive_a_write(self):
    # Open Brush embeds edited voxel models
    import zipfile
    with copy_of_tilt(as_filename=True) as filename:
      with zipfile.ZipFile(filename, 'a') as zf:
        zf.writestr('vox/widgets/0.vox', b'VOX ')
      Tilt(filename).write_sketch()
      with zipfile.ZipFile(filename) as zf:
        self.assertEqual(zf.read('vox/widgets/0.vox'), b'VOX ')
      with open(filename, 'rb') as inf:
        self.assertEqual(inf.read(4), b'tilT')


if __name__ == '__main__':
  unittest.main()
