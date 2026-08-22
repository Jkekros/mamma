# Calibrate a camera rig with ChArUco

MAMMA includes an OpenCV calibration workspace in the GUI's **Calibration**
tab. The recommended workflow deliberately separates two different jobs:

1. estimate each camera's intrinsics with a small handheld board, and
2. place each camera in one metric world with several measured boards fixed to
   the ground.

This avoids requiring one physically large board. The generated YAML contains
camera intrinsics, OpenCV Brown distortion, metric camera positions, and
Hamilton `[w, x, y, z]` orientations.

## Recommended target: measured ground array

The printable pack contains several ChArUco boards with non-overlapping marker
IDs. Because every board has a unique identity and a measured ground pose, a
camera only needs to see a useful subset of the array.

1. Select **Ground array** in the Calibration tab.
2. Choose the board dimensions. Use a size that is practical to print but
   remains clearly visible from the cameras.
3. Add one row for every physical board. Enter its unique name, centre X/Y in
   millimetres, and yaw in degrees.
4. Generate the printable pack. Print at **100% / actual size** with page
   fitting disabled.
5. Measure the printed square pitch and marker size. Reprint if scaling is
   wrong.
6. Mount every sheet to a rigid, flat backing. Do not use loose paper.
7. Place each board flat at its entered centre and yaw. The printed board's
   right edge defines its yaw direction: 0 degrees points along world +X and
   positive yaw turns toward +Y.

The first board centre is a convenient survey origin, but it does not have to
be. Use one repeatable physical datum for all X/Y measurements. World +Z is up.
The pack includes `ground_layout.csv` and a manifest recording the exact board
IDs and poses. Regenerate and reprint the entire pack if board ordering or
target dimensions change.

Spread boards through the capture area and vary their yaw. Avoid putting every
board on one narrow line. More spatial spread generally constrains the camera
pose better. Two boards are accepted, while four to eight visible across the
rig is a more robust starting point.

## Stage 1: record intrinsics with a small board

Use `BOARD_01` from the generated pack as a handheld intrinsic target before
mounting it on the ground. Record it separately in front of every camera. The
clips do not need to be synchronized, and a camera may have several clips.

- Keep the final recording resolution, focus, zoom, stabilization, and camera
  processing settings. Changing them later can invalidate the intrinsics.
- Bring the small board close enough to occupy roughly 20-60% of the image.
- Cover the centre, edges, and all four corners of the image.
- Include changes in distance and strong but detectable board tilts.
- Move slowly enough to avoid blur, glare, and rolling-shutter deformation.
- Aim for at least 15-30 sharp, diverse detected views per camera.
- Name clips with the camera ID first, such as `A001_take01.mp4` and
  `A001_take02.mp4`. The UI auto-assigns these and also provides a manual camera
  selector.

In **Intrinsics**, choose **New small-board recordings** and scan the folder.
MAMMA distributes its samples across all clips assigned to each camera.

If a valid MAMMA calibration already exists, choose **Reuse existing
intrinsics** instead. Camera names and resolutions must match exactly. Only
OpenCV Brown/radtan intrinsics can currently be reused by this solver.

## Stage 2: record the static ground array

After the boards have been surveyed, keep them completely fixed and record the
array from every camera. These recordings do not need a common start time:
MAMMA chooses the strongest detected frame independently for each camera.

- Do not move any board between camera recordings.
- Keep camera settings identical to the intrinsic recordings.
- Make several uniquely identified boards visible where practical.
- Avoid people, equipment, or reflections obscuring the boards.
- A short, sharp clip is sufficient; a still interval gives the automatic
  frame search several good candidates.
- Use one extrinsic recording per camera, named `A001.mp4`, `B001.mp4`, etc.

Scan this folder in **Ground-array recordings**. Check that its camera names
match the intrinsic assignments and the names used by MAMMA capture footage.

## Solve and inspect

1. Leave **Extrinsic frame** empty to search each ground-array recording
   automatically, or enter a frame index that is valid in every recording.
2. Choose an output such as
   `configs/examples/calib/my_capture.yaml`.
3. Run the two-stage calibration.
4. Inspect every overlay. Corner dots should sit on printed corners and axes
   should follow the surveyed ground plane.
5. Review the per-camera extrinsic error and detected corner count. If a camera
   is weak, improve its view of the array rather than changing that camera's
   coordinates by hand.
6. Use the YAML as the capture calibration and set `undistort: true` in the
   task preset.

For newly estimated intrinsics, the result also reports intrinsic RMS, image
coverage, usable views, and rejected views. When intrinsics are reused those
fields are intentionally blank. The Good/Review/Weak badge is a screening aid,
not a physical guarantee. Validate the final rig by projecting known 3D points
or a reconstructed mesh into every camera.

## Cube and single-board alternatives

The six-face cube is useful when all cameras share synchronized footage and a
rigid cube can be built accurately. Its faces use non-overlapping marker IDs,
and one common still frame defines the shared world.

The single planar board is the simplest option, but every camera must see it
at one synchronized anchor frame. Lay it flat at that frame so its centre is
the world origin and its normal is +Z.

For both alternatives, move the target throughout each image for intrinsic
coverage and include one synchronized, completely still anchor frame.

## Command-line entry point

The GUI calls the same reusable module available to scripts:

```powershell
conda run -n mamma python -m capture.charuco_calibration target-pack `
  --target target.json --out charuco_ground_array.zip

conda run -n mamma python -m capture.charuco_calibration calibrate `
  --job calibration_job.json
```

The calibration job matches the UI payload. It contains `videos`, `target`,
`sampling`, `outputPath`, and either `intrinsicVideos` or
`intrinsicCalibrationPath`.
