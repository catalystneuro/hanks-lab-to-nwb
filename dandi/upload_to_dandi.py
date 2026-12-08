"""Upload converted Hanks lab NWB files, and the videos they link to, to a Dandiset.

Usage, from the repository root:

    uv run python dandi/upload_to_dandi.py <nwb_dir_path> <dandiset_id> --archive sandbox
    uv run python dandi/upload_to_dandi.py <nwb_dir_path> <dandiset_id> --archive production

Add ``--validate_only`` to run every step except the upload.

The steps are described in dandi/README.md. Steps 2 to 5 run the ``dandi`` command line tool, and
each command is printed before it runs. In short:

1. Run NWB Inspector on the converted files and stop if it reports an error.
2. Download the ``dandiset.yaml`` of the Dandiset into ``<nwb_dir_path>/../dandiset_upload/<dandiset_id>``.
3. Copy the NWB files and their videos into that folder under the names DANDI requires
   (``dandi organize``), and rewrite the video path stored in each NWB file to the new location.
4. Validate the organized folder (``dandi validate``).
5. Upload it (``dandi upload``).
6. Print the validation status the archive reports for the Dandiset and its metadata.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from nwbinspector import Importance, inspect_all, load_config

from dandi.dandiapi import DandiAPIClient

# Name of the dandi instance, website and API key variable for each value of --archive.
ARCHIVES = {
    "production": dict(instance="dandi", url="https://dandiarchive.org", api_key_variable="DANDI_API_KEY"),
    "sandbox": dict(
        instance="dandi-sandbox", url="https://sandbox.dandiarchive.org", api_key_variable="DANDI_SANDBOX_API_KEY"
    ),
}


def run_dandi(*arguments: str | Path):
    """Print and run one ``dandi`` command, and stop if it fails.

    The ``dandi`` program next to the Python that runs this script is used, so it is the one of the
    project environment and not another one installed on the computer.
    """
    dandi_program = Path(sys.executable).parent / ("dandi.exe" if os.name == "nt" else "dandi")
    command = ["dandi", *[str(argument) for argument in arguments]]
    print("  $ " + " ".join(f'"{part}"' if " " in part else part for part in command))
    subprocess.run([str(dandi_program), *command[1:]], check=True)


def upload_to_dandi(
    nwb_dir_path: str | Path,
    dandiset_id: str,
    archive: str,
    validate_only: bool = False,
):
    """Inspect, organize, validate and upload the NWB files of a folder to a Dandiset.

    Parameters
    ----------
    nwb_dir_path :
        Folder with the converted ``sub-{subject_id}_ses-{session_id}.nwb`` files, as written by
        convert_session.py or convert_all_sessions.py. Files in sub-folders (``nwb_stub``) are not
        uploaded.
    dandiset_id :
        Six-digit ID of the Dandiset, for example "001973". The Dandiset must already exist.
    archive :
        "production" for https://dandiarchive.org or "sandbox" for https://sandbox.dandiarchive.org.
    validate_only :
        If True, stop after validating the organized folder, without uploading.
    """
    nwb_dir_path = Path(nwb_dir_path).resolve()
    archive_info = ARCHIVES[archive]
    api_key_variable = archive_info["api_key_variable"]
    if not os.environ.get(api_key_variable):
        raise ValueError(
            f"The environment variable {api_key_variable} is not set. Copy your API key from "
            f"{archive_info['url']} (click your initials in the top right corner) and set it; see dandi/README.md."
        )

    nwbfile_paths = sorted(nwb_dir_path.glob("*.nwb"))
    if not nwbfile_paths:
        raise ValueError(f"No .nwb files were found in {nwb_dir_path}.")
    print(f"Found {len(nwbfile_paths)} NWB file(s) in {nwb_dir_path}.")

    # 1. NWB Inspector, with the DANDI configuration. CRITICAL and above block an upload.
    print("\nStep 1: NWB Inspector")
    blocking_messages = []
    for nwbfile_path in nwbfile_paths:
        messages = list(inspect_all(path=nwbfile_path, config=load_config("dandi"), progress_bar=False))
        blocking = [message for message in messages if message.importance.value >= Importance.CRITICAL.value]
        print(f"  {nwbfile_path.name}: {len(messages)} message(s), {len(blocking)} that block the upload")
        blocking_messages.extend(blocking)
    if blocking_messages:
        for message in blocking_messages:
            print(f"  {message.importance.name} {message.file_path} {message.location}: {message.message}")
        raise RuntimeError(
            "NWB Inspector reported problems that DANDI does not accept. Fix them, convert again and rerun. "
            f"For the full report run: uv run nwbinspector {nwb_dir_path} --config dandi"
        )

    # 2. A local copy of the Dandiset that holds only its dandiset.yaml.
    print("\nStep 2: download dandiset.yaml")
    organized_dir_path = nwb_dir_path.parent / "dandiset_upload"
    dandiset_dir_path = organized_dir_path / dandiset_id
    if dandiset_dir_path.exists():
        # Left over from an earlier run. It is rebuilt from the NWB files every time.
        shutil.rmtree(dandiset_dir_path)
    organized_dir_path.mkdir(exist_ok=True)
    run_dandi(
        "download",
        "--download",
        "dandiset.yaml",
        "--output-dir",
        organized_dir_path,
        f"{archive_info['url']}/dandiset/{dandiset_id}/draft",
    )
    if not (dandiset_dir_path / "dandiset.yaml").exists():
        raise RuntimeError(
            f"Could not download dandiset.yaml for Dandiset {dandiset_id} from {archive_info['url']}. Check the "
            f"ID, that the Dandiset exists on the {archive} archive, and that your account is one of its owners."
        )

    # 3. Copy the NWB files and the videos they link to into the DANDI layout. The NWB files are
    # copied, not moved, because the video path inside each copy is rewritten to the new location.
    print("\nStep 3: organize")
    run_dandi(
        "organize",
        "--dandiset-path",
        dandiset_dir_path,
        "--files-mode",
        "copy",
        "--update-external-file-paths",
        "--media-files-mode",
        "copy",
        *nwbfile_paths,
    )
    organized_nwbfile_paths = sorted(dandiset_dir_path.rglob("*.nwb"))
    if len(organized_nwbfile_paths) != len(nwbfile_paths):
        raise RuntimeError(
            f"{len(nwbfile_paths)} NWB file(s) were given but {len(organized_nwbfile_paths)} were organized into "
            f"{dandiset_dir_path}. Two files with the same subject and session ID are organized under one name."
        )
    for path in sorted(path for path in dandiset_dir_path.rglob("*") if path.is_file()):
        print(f"  {path.relative_to(dandiset_dir_path)}")

    # 4. The validation the archive will apply. The command fails, and the script stops, on an error.
    print("\nStep 4: validate")
    run_dandi("validate", dandiset_dir_path)

    if validate_only:
        print(f"\n--validate_only was given, so nothing was uploaded. The organized files are in {dandiset_dir_path}.")
        return

    # 5. Upload. A file already in the Dandiset is uploaded again only if the local copy is newer.
    print(f"\nStep 5: upload to {archive_info['url']}/dandiset/{dandiset_id}")
    run_dandi("upload", "--dandi-instance", archive_info["instance"], dandiset_dir_path)

    # 6. What the archive says about the Dandiset, including its metadata (title, contributors, ...).
    print("\nStep 6: status of the Dandiset on the archive")
    with DandiAPIClient.for_dandi_instance(archive_info["instance"], token=os.environ[api_key_variable]) as client:
        info = client.get(f"/dandisets/{dandiset_id}/versions/draft/info/")
    print(f"  status: {info['status']}, assets: {info['asset_count']}")
    for error in info["version_validation_errors"]:
        print(f"  Dandiset metadata: {error['field']}: {error['message']}")
    for error in info["asset_validation_errors"]:
        print(f"  asset {error.get('path', '')}: {error['field']}: {error['message']}")
    print(f"\nDone. The organized copy in {dandiset_dir_path} can be deleted.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Upload converted Hanks lab NWB files to a Dandiset.")
    parser.add_argument("nwb_dir_path", type=Path, help="Folder with the converted .nwb files")
    parser.add_argument("dandiset_id", type=str, help='Six-digit Dandiset ID, for example "001973"')
    parser.add_argument(
        "--archive",
        choices=list(ARCHIVES),
        required=True,
        help="'sandbox' for a test upload to sandbox.dandiarchive.org, 'production' for dandiarchive.org",
    )
    parser.add_argument("--validate_only", action="store_true", help="Run every step except the upload")
    args = parser.parse_args()

    upload_to_dandi(
        nwb_dir_path=args.nwb_dir_path,
        dandiset_id=args.dandiset_id,
        archive=args.archive,
        validate_only=args.validate_only,
    )
