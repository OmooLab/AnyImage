"""Verify standalone artifacts and edition switching in a fresh Blender process."""

import os
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from tools import pack, validate_extensions
from tools.editions import AI_PATHS, edition_sources


def test_editions_select_their_entry_point_api_and_runtime():
    full = edition_sources(pack.SOURCE_DIR, "full")
    lite = edition_sources(pack.SOURCE_DIR, "lite")
    for filename in ("__init__.py", "api.py", "runtime.py"):
        path = Path(filename)
        alternate = path.with_suffix(".lite.py")
        assert full[path] == pack.SOURCE_DIR / path
        assert lite.pop(path) == pack.SOURCE_DIR / alternate
        assert alternate not in full and alternate not in lite
    for relative, source in lite.items():
        assert source == full[relative], relative


def test_lite_contents_and_dependencies(tmp_path):
    wheel = tmp_path / f"blendjob-{metadata.version('blendjob')}-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    with patch.object(pack, "DIST_DIR", tmp_path):
        full = pack._build_extension("windows-x64", [wheel], "full")
        lite = pack._build_extension("windows-x64", [wheel], "lite")
    assert full != lite
    with ZipFile(lite) as archive, ZipFile(full) as other:
        full_manifest = tomllib.loads(other.read("blender_manifest.toml").decode())
        assert full_manifest["id"] == "anyimage"
        assert full_manifest["name"] == "Any Image"
        manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
        assert manifest["id"] == full_manifest["id"]
        assert manifest["name"] == full_manifest["name"]
        assert "network" not in manifest["permissions"]
        assert archive.read("assets/O_AnyImage.blend") == other.read("assets/O_AnyImage.blend")
        assert archive.read("licenses/color-palette.txt") == other.read("licenses/color-palette.txt")
        assert not any(name.startswith("server/") for name in archive.namelist())
        for filename in ("__init__.py", "api.py", "runtime.py"):
            source = pack.SOURCE_DIR / filename
            assert archive.read(filename) == source.with_suffix(".lite.py").read_bytes()
            assert other.read(filename) == source.read_bytes()
        assert "common/image_input.py" not in archive.namelist()
        assert "common/image_input.py" in other.namelist()
        assert not any(
            name == excluded or name.startswith(excluded + "/")
            for name in archive.namelist()
            for excluded in AI_PATHS
        )
    with patch.object(validate_extensions, "subprocess") as validator_process:
        validate_extensions.validate_archives([full, lite])
    assert validator_process.run.call_count == 2


def test_archive_requires_the_manifest_blendjob_version(tmp_path):
    wheel = tmp_path / "blendjob-0.0.1-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    with patch.object(pack, "DIST_DIR", tmp_path):
        archive = pack._build_extension("windows-x64", [wheel], "lite")
    with pytest.raises(ValueError, match="wheels"):
        validate_extensions.validate_archives([archive])


@pytest.mark.parametrize("first", ["full", "lite"])
def test_artifacts_register_and_switch_without_interference(tmp_path, first):
    for edition, repository in (("full", "first_repo"), ("lite", "second_repo")):
        with patch.object(pack, "DIST_DIR", tmp_path):
            archive_path = pack._build_extension("windows-x64", [], edition)
        repository_path = tmp_path / repository
        repository_path.mkdir()
        (repository_path / "__init__.py").touch()
        with ZipFile(archive_path) as archive:
            archive.extractall(repository_path / "anyimage")
    script = tmp_path / "check.py"
    script.write_text(
        """
import importlib
import importlib.abc
from inspect import signature
import sys
import os
from pathlib import Path
from typing import get_args
from unittest.mock import Mock
from types import SimpleNamespace
import numpy as np
sys.modules["PIL"] = None
sys.modules["scipy"] = None
import bpy

for module in Path(bpy.utils.resource_path("LOCAL")).glob("python/lib/**/site-packages/PyOpenColorIO"):
    sys.path.insert(0, str(module.parent))

package_root = (Path(__file__).parent / 'second_repo' / 'anyimage').resolve()
def audit_readonly_package(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0])).resolve()
        if path.is_relative_to(package_root) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            raise PermissionError(f'Read-only installation: {path}')
sys.addaudithook(audit_readonly_package)

class RejectAI(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'onnxruntime', 'torch', 'server'} or '.server' in fullname:
            raise AssertionError(f'Lite imported AI code: {fullname}')

blocker = RejectAI()
sys.meta_path.insert(0, blocker)
lite = importlib.import_module('second_repo.anyimage')
bpy.context.preferences.system.use_online_access = False
lite.register()
settings = bpy.context.scene.anyimage_settings
assert settings.cutout_edge_length > 0
assert not hasattr(settings, 'cutout_generate_normal')
assert not hasattr(lite.PreferencesLite, 'storage_root')
assert lite.runtime.server is None
shared_api = (
    'paste_clipboard_image', 'cutout', 'bake_mesh', 'frame', 'mask', 'rectify',
    'to_plane', 'to_world', 'extract_frames', 'set_color_ref', 'match_color_ref',
    'create_seamless_group', 'set_seamless_group', 'unused_sequences', 'clean_unused_sequences',
)
ai_api = (
    'remove_bg', 'upscale', 'to_depth_plane', 'to_relief_plane',
    'to_panorama', 'ai_status', 'setup_ai_server', 'download_model', 'unload_models',
)

def verify_api(addon, names):
    assert sorted(addon.api.__all__) == sorted(names)
    assert {name for name in vars(addon.api) if not name.startswith('_')} == set(names)
    for name in names:
        function = getattr(addon.api, name)
        assert callable(function) and getattr(addon, name) is function, name

verify_api(lite, shared_api)
lite_params = signature(lite.cutout).parameters
assert 'generate_normal' not in lite_params
assert set(get_args(lite_params['shape'].annotation)) == {'FLAT', 'SOLID'}
assert not any(hasattr(lite, name) or hasattr(lite.api, name) for name in ai_api)
assert 'cancel_job' in dir(bpy.ops.anyimage)
assert 'setup_server' not in dir(bpy.ops.anyimage)
assert 'start_server' not in dir(bpy.ops.anyimage)
assert not hasattr(bpy.types, 'ANYIMAGE_PT_server')
image = bpy.data.images.new('Lite source', width=4, height=4, alpha=True)
image.pixels.foreach_set(np.ones(4 * 4 * 4, dtype=np.float32))
source = bpy.data.objects.new('Lite source', None)
source.empty_display_type = 'IMAGE'
source.data = image
bpy.context.collection.objects.link(source)
bpy.context.view_layer.objects.active = source
source.select_set(True)
objects = set(bpy.context.scene.objects)
for shape in ('DEPTH_SOLID', 'DEPTH_SYMMETRY'):
    done = []
    rejected = lite.cutout(source, shape=shape, on_done=done.append)
    assert done == [rejected] and rejected.state == 'failed' and shape in rejected.error
assert set(bpy.context.scene.objects) == objects
job = lite.cutout(source)
assert job.wait().type == 'MESH' and not lite.runtime.jobs
assert job.result.modifiers[0].node_group.name == 'O Cutout'
assert lite.bake_mesh(job.result) == job.result and not job.result.modifiers
result = lite.cutout(source, shape='SOLID', mode='SHELL').wait()
assert result.type == 'MESH' and result.modifiers[0].node_group.name == 'O Cutout'
bpy.context.view_layer.objects.active = result
assert bpy.ops.anyimage.bake_mesh() == {'FINISHED'} and not result.modifiers
bpy.context.view_layer.objects.active = source
plane_source = source.copy()
bpy.context.collection.objects.link(plane_source)
assert bpy.ops.anyimage.to_world() == {'FINISHED'}
world = bpy.context.scene.world
assert world.name == image.name
texture = next(node for node in world.node_tree.nodes if node.type == 'TEX_ENVIRONMENT')
assert tuple(texture.image.size) == (4, 2)
assert bpy.data.objects.get('Lite source') is None
bpy.context.view_layer.objects.active = plane_source
assert bpy.ops.anyimage.to_plane() == {'FINISHED'}
from second_repo.anyimage.common.color_image import save_color_png
folder = Path(__file__).parent
for number in (4, 5):
    rgba = np.full((4, 8, 4), (number * 32, 0, 0, 128), dtype=np.uint8)
    save_color_png(rgba, folder / f'clip{number:04}.png')
clip = bpy.data.objects.new('Lite sequence', None)
clip.empty_display_type = 'IMAGE'
clip.data = bpy.data.images.load(str(folder / 'clip0004.png'))
clip.data.source = 'SEQUENCE'
clip.image_user.use_cyclic = False
clip.image_user.use_auto_refresh = False
clip.image_user.frame_start = 76
clip.image_user.frame_duration = 2
clip.image_user.frame_offset = 3
bpy.context.collection.objects.link(clip)
bpy.context.view_layer.objects.active = clip
bpy.ops.wm.save_as_mainfile(filepath=str(folder / 'lite.blend'))
assert bpy.ops.anyimage.to_plane() == {'FINISHED'}
node = next(n for n in bpy.context.object.active_material.node_tree.nodes if n.type == 'TEX_IMAGE')
assert node.image.source == 'SEQUENCE' and node.image.colorspace_settings.name == 'Linear Rec.709'
assert node.image_user.use_cyclic and node.image_user.use_auto_refresh
assert (node.image_user.frame_start, node.image_user.frame_offset, node.image_user.frame_duration) == (76, 3, 2)
assert len(list((folder / 'AnyImage').rglob('*.exr'))) == 2
assert not lite.runtime.jobs and 'blendjob.server' not in sys.modules
lite.unregister()
sys.meta_path.remove(blocker)
full = importlib.import_module('first_repo.anyimage')
verify_api(full, shared_api + ai_api)
full_params = signature(full.cutout).parameters
assert full_params['generate_normal'].default is None
assert set(get_args(full_params['shape'].annotation)) == {'FLAT', 'SOLID', 'DEPTH_SOLID', 'DEPTH_SYMMETRY'}
# The bpy wheel has no application event loop. Test real RNA registration while
# replacing the server polling timer, whose lifecycle has separate unit coverage.
full.runtime._ensure_timer = Mock()
first, second = (full, lite) if sys.argv[1] == 'full' else (lite, full)
first.register()
color = importlib.import_module(first.__name__ + '.features.color_match.matching')
pixels = np.random.default_rng(1).random((32, 32, 4), dtype=np.float32)
if first is full:
    from first_repo.anyimage.common.image_input import prepare_ai_input
    path = prepare_ai_input(SimpleNamespace(is_float=False), pixels, path=folder / 'input.npy', max_input_size=16)
    assert np.load(path).shape == (16, 16, 4)
mapping = color.build_color_mapping(color.prepare_color_reference(pixels), pixels)
assert np.isfinite(color.build_color_match(mapping, pixels).lightness_delta).all()
mesh = importlib.import_module(first.__name__ + '.features.cutout.mesh')
balloon = importlib.import_module(first.__name__ + '.features.cutout.balloon')
points, faces, boundary, _, _ = mesh.build_mesh(np.ones((16, 16), dtype=bool), 4)
assert balloon.poisson_balloon_profile(points, faces, boundary).max() > 0
from blendjob.jobs import Job
assert bpy.types.ANYIMAGE_PT_jobs is first.JobsPanel
assert not first.JobsPanel.poll(bpy.context)
jobs = first.runtime.jobs
jobs.extend([Job(first.runtime, 'one', {}, state='running'), Job(first.runtime, 'two', {})])
assert first.JobsPanel.poll(bpy.context)
assert bpy.ops.anyimage.cancel_job(job_id=jobs[1].id) == {'FINISHED'}
assert not jobs[0].cancelled and jobs[1].cancelled
assert not any(
    item.type == 'ESC' and item.idname in {'anyimage.cancel_job', 'anyimage.cancel_setup'}
    for keymap in bpy.context.window_manager.keyconfigs.addon.keymaps
    for item in keymap.keymap_items
)
assert bpy.ops.anyimage.cancel_job() == {'CANCELLED'}
assert not jobs[0].cancelled
assert bpy.ops.anyimage.cancel_job(job_id=jobs[0].id) == {'FINISHED'}
assert jobs[0].cancelled
jobs.clear()
assert not first.JobsPanel.poll(bpy.context)
assert bpy.types.ANYIMAGE_PT_color_match is first.ColorMatchPanel
assert hasattr(bpy.types, 'ANYIMAGE_PT_server') == (first is full)
assert ('open_storage' in dir(bpy.ops.anyimage)) == (first is full)
assert ('cancel_setup' in dir(bpy.ops.anyimage)) == (first is full)
assert bpy.types.ANYIMAGE_PT_danger_zone is (full.DangerZonePanel if first is full else lite.DangerZonePanelLite)
for name in first.api.__all__:
    if name not in {'ai_status', 'unused_sequences'}:
        assert name in dir(bpy.ops.anyimage), name
selection = first.CutoutGesture
assert bpy.types.Operator.bl_rna_get_subclass_py(selection.bl_rna.identifier) is selection
assert selection.show_shape_menu.__module__.endswith('.ai_operators' if first is full else '.operators')
assert hasattr(bpy.context.scene.anyimage_settings, 'cutout_generate_normal') == (first is full)
first.unregister()
assert not hasattr(bpy.types.Scene, 'anyimage_settings')
second.register()
assert ('open_storage' in dir(bpy.ops.anyimage)) == (second is full)
assert ('cancel_setup' in dir(bpy.ops.anyimage)) == (second is full)
assert hasattr(bpy.context.scene.anyimage_settings, 'cutout_generate_normal') == (second is full)
second.unregister()
assert not hasattr(bpy.types.Scene, 'anyimage_settings')
print('Edition isolation verified')
""",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    for suffix in ("RESOURCES", "CONFIG", "SCRIPTS", "EXTENSIONS", "DATAFILES"):
        directory = tmp_path / "blender-user" / suffix.lower()
        directory.mkdir(parents=True, exist_ok=True)
        environment["BLENDER_USER_" + suffix] = str(directory)
    result = subprocess.run(
        [sys.executable, str(script), first],
        cwd=tmp_path,
        env=environment,
        text=True,
        capture_output=True,
        timeout=90,
    )
    assert result.returncode == 0, f"Exit {result.returncode}: {result.stdout}{result.stderr}"
    assert "Edition isolation verified" in result.stdout


def test_pack_selects_editions_and_platforms():
    with (
        patch.object(pack.subprocess, "run"),
        patch.object(pack, "build_all", return_value=[]) as build,
    ):
        pack.main(["--platform", "windows-x64"])
        build.assert_called_once_with(("full", "lite"), ("windows-x64",))
    with (
        patch.object(pack.subprocess, "run"),
        patch.object(pack, "build_all", return_value=[]) as build,
    ):
        pack.main(["--edition", "lite"])
        build.assert_called_once_with(("lite",), pack.PLATFORMS)
    with pytest.raises(SystemExit):
        pack.main(["--local", "--edition", "lite"])


def test_base_source_list_rejects_missing_files(tmp_path):
    with pytest.raises(RuntimeError, match="Missing edition source"):
        edition_sources(tmp_path, "lite")
