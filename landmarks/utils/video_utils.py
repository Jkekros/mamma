import glob
import os
import tempfile

import imageio_ffmpeg


def create_video_from_images(images_folder, output_path, img_format="img_%04d.jpg"):
    """Encode the numbered frames under ``images_folder`` into an MP4 via ffmpeg.

    Returns True on success, False when the input folder has no frames
    matching ``img_format`` (silent no-op — the preview is optional) or
    when ffmpeg itself errors out (logged with ffmpeg's stderr so the
    real failure is visible, not just the Python wrapper exit code).
    """
    import subprocess

    # Skip the call entirely when there are no input frames on disk —
    # otherwise ffmpeg returns rc=1 and the bare except below would
    # mask a benign "preview was disabled" condition as an "error".
    sample_glob = os.path.join(
        images_folder,
        img_format.replace("%04d", "*"),
    )
    frame_paths = sorted(glob.glob(sample_glob))
    if not frame_paths:
        return False

    # Saved preview frames retain their source frame numbers (0, 20, 40, ...),
    # so the image2 ``%04d`` demuxer would stop at the first numbering gap.
    # A concat manifest lets ffmpeg consume the frames in sorted order instead.
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".ffconcat", dir=images_folder,
        encoding="utf-8", delete=False,
    ) as manifest:
        manifest_path = manifest.name
        manifest.write("ffconcat version 1.0\n")
        for frame_path in frame_paths:
            escaped_path = os.path.abspath(frame_path).replace("\\", "/").replace("'", "'\\''")
            manifest.write(f"file '{escaped_path}'\n")
            manifest.write("duration 0.0333333333\n")
        # Repeat the last entry so the concat demuxer honors its duration.
        manifest.write(f"file '{escaped_path}'\n")

    ffmpeg_command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-f", "concat",
        "-safe", "0",
        "-i", manifest_path,
        "-vf", "scale=iw:ih",
        "-c:v", "libx264",
        "-crf", "23",
        "-r", "30",
        "-pix_fmt", "yuv420p", "-y",
        output_path,
    ]

    try:
        # capture_output so ffmpeg's stderr surfaces in the message below
        # instead of the python-wrapper "non-zero exit status N" alone.
        subprocess.run(ffmpeg_command, check=True, capture_output=True, text=True)
        print(f"Video successfully created: {output_path}")
        return True
    except subprocess.CalledProcessError as e:
        stderr_tail = (e.stderr or "").strip().splitlines()[-5:]
        print(
            f"Error occurred while creating the video {output_path!r}: "
            f"ffmpeg rc={e.returncode}. Last stderr lines:\n  "
            + "\n  ".join(stderr_tail)
        )
        return False
    except OSError as e:
        print(f"Could not start ffmpeg while creating {output_path!r}: {e}")
        return False
    finally:
        try:
            os.remove(manifest_path)
        except OSError:
            pass
