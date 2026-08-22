"""Export MAMMA SMPL-X predictions as animated Blender rigs.

This script is launched by Blender, not by the MAMMA Python environment::

    blender --background --python scripts/export_smplx_rig_blender.py -- \
        --input-dir output/ma_3d/.../sequence \
        --model data/body_models/smplx_locked_head/smplx/SMPLX_NEUTRAL.npz \
        --output-dir output/ma_3d/.../sequence/rig_exports --format fbx

The exported mesh uses the SMPL-X linear-blend skinning weights. SMPL-X pose
corrective blend shapes are intentionally not baked: keeping the result as a
normal armature is what makes it retargetable as a humanoid in DCC tools and
game engines.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix


SMPLX_JOINT_NAMES = [
    "pelvis", "left_hip", "right_hip", "spine1", "left_knee",
    "right_knee", "spine2", "left_ankle", "right_ankle", "spine3",
    "left_foot", "right_foot", "neck", "left_collar", "right_collar",
    "head", "left_shoulder", "right_shoulder", "left_elbow",
    "right_elbow", "left_wrist", "right_wrist", "jaw",
    "left_eye_smplhf", "right_eye_smplhf", "left_index1", "left_index2",
    "left_index3", "left_middle1", "left_middle2", "left_middle3",
    "left_pinky1", "left_pinky2", "left_pinky3", "left_ring1",
    "left_ring2", "left_ring3", "left_thumb1", "left_thumb2",
    "left_thumb3", "right_index1", "right_index2", "right_index3",
    "right_middle1", "right_middle2", "right_middle3", "right_pinky1",
    "right_pinky2", "right_pinky3", "right_ring1", "right_ring2",
    "right_ring3", "right_thumb1", "right_thumb2", "right_thumb3",
]

# Useful when configuring Unity's Humanoid Avatar or an Unreal IK Retargeter.
# The exported bone names remain lossless SMPL-X names; this mapping is also
# written to rig_manifest.json beside the FBX/GLB files.
HUMANOID_BONE_MAP = {
    "hips": "pelvis",
    "spine": "spine1",
    "chest": "spine2",
    "upper_chest": "spine3",
    "neck": "neck",
    "head": "head",
    "left_shoulder": "left_collar",
    "left_upper_arm": "left_shoulder",
    "left_lower_arm": "left_elbow",
    "left_hand": "left_wrist",
    "right_shoulder": "right_collar",
    "right_upper_arm": "right_shoulder",
    "right_lower_arm": "right_elbow",
    "right_hand": "right_wrist",
    "left_upper_leg": "left_hip",
    "left_lower_leg": "left_knee",
    "left_foot": "left_ankle",
    "left_toes": "left_foot",
    "right_upper_leg": "right_hip",
    "right_lower_leg": "right_knee",
    "right_foot": "right_ankle",
    "right_toes": "right_foot",
}

# SMPL-X: X right, Y up, Z forward-ish. Blender: X right, Y forward, Z up.
# This is a proper rotation (det=+1), so triangle winding remains unchanged.
SMPL_TO_BLENDER = np.asarray(
    [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
    dtype=np.float64,
)


def _parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--format", choices=("fbx", "glb"), default="fbx")
    parser.add_argument("--fps", type=float, default=30.0)
    parser.add_argument(
        "--max-influences", type=int, default=4,
        help="Maximum skinning influences per vertex (default: 4 for engines).",
    )
    return parser.parse_args(argv)


def _axis_angle_to_matrix(vector: np.ndarray) -> np.ndarray:
    angle = float(np.linalg.norm(vector))
    if angle < 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z = vector / angle
    skew = np.asarray([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + math.sin(angle) * skew + (1.0 - math.cos(angle)) * (skew @ skew)


def _clear_scene() -> None:
    bpy.ops.object.mode_set(mode="OBJECT") if bpy.context.object and bpy.context.object.mode != "OBJECT" else None
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for datablocks in (bpy.data.meshes, bpy.data.armatures, bpy.data.materials, bpy.data.actions):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)


def _shaped_template(
    model: dict[str, np.ndarray],
    betas: np.ndarray,
    custom_template: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    v_template = np.asarray(
        custom_template if custom_template is not None else model["v_template"],
        dtype=np.float64,
    )
    shapedirs = np.asarray(model["shapedirs"], dtype=np.float64)
    n_betas = min(int(betas.size), int(shapedirs.shape[-1]))
    vertices = v_template + np.tensordot(shapedirs[:, :, :n_betas], betas[:n_betas], axes=([2], [0]))
    joints = np.asarray(model["J_regressor"], dtype=np.float64) @ vertices
    return vertices, joints


def _bone_tail(joint_index: int, joints: np.ndarray, parents: np.ndarray) -> np.ndarray:
    children = np.flatnonzero(parents == joint_index)
    if children.size:
        # Prefer the longest child offset. This keeps spine/limb bones stable
        # when a joint also owns several short finger or facial branches.
        offsets = joints[children] - joints[joint_index]
        child = int(children[np.argmax(np.linalg.norm(offsets, axis=1))])
        tail = joints[child]
    elif joint_index > 0 and 0 <= int(parents[joint_index]) < len(joints):
        offset = joints[joint_index] - joints[int(parents[joint_index])]
        tail = joints[joint_index] + offset * 0.35
    else:
        tail = joints[joint_index] + np.asarray([0.0, 0.05, 0.0])
    if np.linalg.norm(tail - joints[joint_index]) < 1e-5:
        tail = joints[joint_index] + np.asarray([0.0, 0.05, 0.0])
    return tail


def _add_skin_weights(mesh_obj: bpy.types.Object, weights: np.ndarray, max_influences: int) -> None:
    max_influences = max(1, min(int(max_influences), weights.shape[1]))
    groups = [mesh_obj.vertex_groups.new(name=name) for name in SMPLX_JOINT_NAMES]
    if max_influences < weights.shape[1]:
        selected = np.argpartition(weights, -max_influences, axis=1)[:, -max_influences:]
    else:
        selected = np.broadcast_to(np.arange(weights.shape[1]), weights.shape)

    for vertex_index in range(weights.shape[0]):
        joint_indices = selected[vertex_index]
        joint_weights = weights[vertex_index, joint_indices].astype(np.float64)
        total = float(joint_weights.sum())
        if total <= 1e-12:
            groups[0].add([vertex_index], 1.0, "REPLACE")
            continue
        joint_weights /= total
        for joint_index, weight in zip(joint_indices, joint_weights):
            if weight > 1e-6:
                groups[int(joint_index)].add([vertex_index], float(weight), "REPLACE")


def _create_rig(
    name: str,
    vertices: np.ndarray,
    faces: np.ndarray,
    joints: np.ndarray,
    parents: np.ndarray,
    weights: np.ndarray,
    max_influences: int,
) -> tuple[bpy.types.Object, bpy.types.Object, list[np.ndarray]]:
    vertices_bl = vertices @ SMPL_TO_BLENDER.T
    joints_bl = joints @ SMPL_TO_BLENDER.T

    mesh_data = bpy.data.meshes.new(f"{name}_mesh")
    mesh_data.from_pydata(vertices_bl.tolist(), [], faces.tolist())
    mesh_data.update(calc_edges=True)
    mesh_obj = bpy.data.objects.new(f"{name}_mesh", mesh_data)
    bpy.context.collection.objects.link(mesh_obj)

    material = bpy.data.materials.new(f"{name}_material")
    material.diffuse_color = (0.62, 0.35, 0.22, 1.0)
    mesh_data.materials.append(material)

    armature_data = bpy.data.armatures.new(f"{name}_armature")
    armature_obj = bpy.data.objects.new(f"{name}_rig", armature_data)
    bpy.context.collection.objects.link(armature_obj)
    armature_obj.show_in_front = True
    armature_obj.data.display_type = "OCTAHEDRAL"

    bpy.context.view_layer.objects.active = armature_obj
    armature_obj.select_set(True)
    mesh_obj.select_set(False)
    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = []
    for joint_index, bone_name in enumerate(SMPLX_JOINT_NAMES):
        bone = armature_data.edit_bones.new(bone_name)
        bone.head = joints_bl[joint_index].tolist()
        bone.tail = _bone_tail(joint_index, joints_bl, parents).tolist()
        bone.use_deform = bone_name not in {"jaw", "left_eye_smplhf", "right_eye_smplhf"}
        edit_bones.append(bone)
    for joint_index, bone in enumerate(edit_bones):
        parent_index = int(parents[joint_index])
        if joint_index > 0 and 0 <= parent_index < len(edit_bones):
            bone.parent = edit_bones[parent_index]
            bone.use_connect = False
    bpy.ops.object.mode_set(mode="POSE")
    for pose_bone in armature_obj.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
    bpy.ops.object.mode_set(mode="OBJECT")

    # Cache each edit bone's global rest orientation. Axis-angle rotations in
    # SMPL-X live in model coordinates; Blender pose rotations live in the
    # oriented bone basis, so animation conjugates through this matrix.
    rest_orientations = [
        np.asarray(armature_data.bones[name].matrix_local.to_3x3(), dtype=np.float64)
        for name in SMPLX_JOINT_NAMES
    ]

    _add_skin_weights(mesh_obj, np.asarray(weights, dtype=np.float64), max_influences)
    modifier = mesh_obj.modifiers.new(name="SMPL-X Armature", type="ARMATURE")
    modifier.object = armature_obj
    modifier.use_deform_preserve_volume = False
    mesh_obj.parent = armature_obj

    return mesh_obj, armature_obj, rest_orientations


def _animate(
    armature_obj: bpy.types.Object,
    poses: np.ndarray,
    translations: np.ndarray,
    rest_orientations: list[np.ndarray],
    model: dict[str, np.ndarray],
    fps: float,
) -> None:
    poses = np.asarray(poses, dtype=np.float64).copy()
    if poses.ndim != 2 or poses.shape[1] < len(SMPLX_JOINT_NAMES) * 3:
        raise ValueError(f"Expected pose shape [frames, 165], got {poses.shape}")
    if translations.shape != (poses.shape[0], 3):
        raise ValueError(f"Expected translation shape {(poses.shape[0], 3)}, got {translations.shape}")

    # MAMMA's neutral SMPL-X model uses the articulated hand means. The saved
    # parameters are offsets around those means, so restore them here.
    poses[:, 75:120] += np.asarray(model["hands_meanl"], dtype=np.float64)
    poses[:, 120:165] += np.asarray(model["hands_meanr"], dtype=np.float64)

    scene = bpy.context.scene
    scene.render.fps = max(1, int(round(fps)))
    scene.render.fps_base = scene.render.fps / float(fps)
    scene.frame_start = 1
    scene.frame_end = int(poses.shape[0])

    action = bpy.data.actions.new(name=f"{armature_obj.name}_action")
    armature_obj.animation_data_create()
    armature_obj.animation_data.action = action

    conversion = SMPL_TO_BLENDER
    for frame_index in range(poses.shape[0]):
        keyframe = frame_index + 1
        armature_obj.location = (conversion @ translations[frame_index]).tolist()
        armature_obj.keyframe_insert(data_path="location", frame=keyframe, group="root_motion")

        for joint_index, bone_name in enumerate(SMPLX_JOINT_NAMES):
            axis_angle = poses[frame_index, joint_index * 3 : (joint_index + 1) * 3]
            rotation_smpl = _axis_angle_to_matrix(axis_angle)
            rotation_blender = conversion @ rotation_smpl @ conversion.T
            orientation = rest_orientations[joint_index]
            rotation_basis = orientation.T @ rotation_blender @ orientation
            pose_bone = armature_obj.pose.bones[bone_name]
            pose_bone.rotation_quaternion = Matrix(rotation_basis.tolist()).to_quaternion()
            pose_bone.keyframe_insert(
                data_path="rotation_quaternion", frame=keyframe, group=bone_name,
            )

    scene.frame_set(1)


def _export_selected(path: Path, file_format: str, mesh_obj: bpy.types.Object, armature_obj: bpy.types.Object) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    mesh_obj.select_set(True)
    armature_obj.select_set(True)
    bpy.context.view_layer.objects.active = armature_obj

    if file_format == "fbx":
        bpy.ops.export_scene.fbx(
            filepath=str(path),
            use_selection=True,
            object_types={"ARMATURE", "MESH"},
            apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_UNITS",
            axis_forward="-Z",
            axis_up="Y",
            add_leaf_bones=False,
            use_armature_deform_only=False,
            bake_anim=True,
            bake_anim_use_all_bones=True,
            bake_anim_use_nla_strips=False,
            bake_anim_use_all_actions=False,
            bake_anim_force_startend_keying=True,
            bake_anim_simplify_factor=0.0,
        )
    else:
        bpy.ops.export_scene.gltf(
            filepath=str(path),
            export_format="GLB",
            use_selection=True,
            export_animations=True,
            export_skins=True,
            export_morph=False,
        )


def export_person(
    prediction_path: Path,
    model: dict[str, np.ndarray],
    output_dir: Path,
    file_format: str,
    fps: float,
    max_influences: int,
) -> dict[str, object]:
    prediction = np.load(prediction_path, allow_pickle=True)
    poses = np.asarray(prediction["smplx_pose"], dtype=np.float64)
    betas = np.asarray(prediction["smplx_betas"], dtype=np.float64).reshape(-1)
    translations = np.asarray(prediction["smplx_translation"], dtype=np.float64)

    person_id = prediction_path.stem.replace("smplx_params_", "")
    custom_template = None
    if "v_template_pred" in prediction.files:
        stored_template = prediction["v_template_pred"]
        if stored_template.shape == ():
            stored_template = stored_template.item()
        if stored_template is not None:
            stored_template = np.asarray(stored_template, dtype=np.float64)
            if stored_template.ndim == 3:
                body_index = int(person_id.rsplit("-", 1)[-1])
                custom_template = stored_template[body_index]
            elif stored_template.shape == np.asarray(model["v_template"]).shape:
                custom_template = stored_template

    vertices, joints = _shaped_template(model, betas, custom_template)
    faces = np.asarray(model["f"], dtype=np.int32)
    weights = np.asarray(model["weights"], dtype=np.float64)
    parents = np.asarray(model["kintree_table"][0], dtype=np.int64)
    parents[0] = -1

    object_name = f"mamma_{person_id}"
    _clear_scene()
    mesh_obj, armature_obj, rest_orientations = _create_rig(
        object_name, vertices, faces, joints, parents, weights, max_influences,
    )
    _animate(armature_obj, poses, translations, rest_orientations, model, fps)

    extension = ".fbx" if file_format == "fbx" else ".glb"
    output_path = output_dir / f"{object_name}{extension}"
    _export_selected(output_path, file_format, mesh_obj, armature_obj)
    print(f"MAMMA_RIG_EXPORTED={output_path}")
    return {
        "source": str(prediction_path),
        "file": str(output_path),
        "person_id": person_id,
        "frames": int(poses.shape[0]),
        "fps": float(fps),
        "bones": len(SMPLX_JOINT_NAMES),
        "custom_template": custom_template is not None,
    }


def main() -> None:
    args = _parse_args()
    input_dir = Path(args.input_dir).resolve()
    model_path = Path(args.model).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    predictions = sorted(input_dir.glob("smplx_params_body_id-*.npz"))
    if not predictions:
        raise FileNotFoundError(f"No smplx_params_body_id-*.npz files under {input_dir}")
    if not model_path.is_file():
        raise FileNotFoundError(f"SMPL-X model not found: {model_path}")

    with np.load(model_path, allow_pickle=True) as model_file:
        model = {key: model_file[key] for key in (
            "v_template", "shapedirs", "J_regressor", "f", "weights",
            "kintree_table", "hands_meanl", "hands_meanr",
        )}

    exports = [
        export_person(path, model, output_dir, args.format, args.fps, args.max_influences)
        for path in predictions
    ]
    manifest = {
        "format": args.format,
        "model": str(model_path),
        "coordinate_system": "Blender Z-up; FBX export uses -Z forward/Y up",
        "pose_correctives": False,
        "max_influences_per_vertex": int(args.max_influences),
        "bone_names": SMPLX_JOINT_NAMES,
        "humanoid_bone_map": HUMANOID_BONE_MAP,
        "exports": exports,
    }
    manifest_path = output_dir / "rig_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"MAMMA_RIG_MANIFEST={manifest_path}")


if __name__ == "__main__":
    main()
