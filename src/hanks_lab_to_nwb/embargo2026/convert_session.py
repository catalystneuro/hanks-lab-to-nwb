"""Convert a single Hanks lab session (WM or bandit task) to NWB."""

import datetime
import pickle
from pathlib import Path
from zoneinfo import ZoneInfo

from neuroconv.utils import dict_deep_update, load_dict_from_file

from hanks_lab_to_nwb.embargo2026 import HanksLabNWBConverter
from hanks_lab_to_nwb.embargo2026.nwbconverter import PROCESSED_SIGNALS
from hanks_lab_to_nwb.utils import patch_fp_metadata_for_session

_METADATA_DIR = Path(__file__).parent / "metadata"

# Per-session and per-subject values (task, AIN channel -> brain region, subject details, time zone)
# live in this file. Edit it to add a session; see the comments inside.
SESSIONS_FILE_PATH = _METADATA_DIR / "sessions.yaml"


def load_session_registry() -> dict:
    """Return the session registry stored in metadata/sessions.yaml.

    Keys: ``timezone``, ``tasks`` (task name -> Bpod protocol), ``subjects`` (subject ID -> sex,
    strain, date of birth, weight), ``regions`` (region abbreviation -> full name) and ``sessions`` (session ID -> task and AIN channel -> region).
    """
    return load_dict_from_file(SESSIONS_FILE_PATH)


def session_to_nwb(
    session_id: int,
    data_dir_path: str | Path,
    output_dir_path: str | Path,
    stub_test: bool = False,
):
    """Convert one Hanks lab session to NWB.

    Writes the Bpod behavior, the processed fiber photometry series and their artifact windows,
    the raw fiber photometry acquisition, the behavior video when ``mov_{session_id}.mp4``
    is present, and the SLEAP pose estimation when ``pose_{session_id}.slp`` is present.
    ``Session_{session_id}.doric`` is required: the session start time is read from it.

    Parameters
    ----------
    session_id :
        Integer session ID (e.g. 119974). Used to locate Session_{session_id}.doric,
        fp_data_{session_id}.pkl, sess_data_{session_id}.pkl and mov_{session_id}.mp4.
        The session and its subject must be registered in metadata/sessions.yaml.
    data_dir_path :
        Directory containing all source files for this session.
    output_dir_path :
        Directory where the .nwb file will be written.
        Sub-directory "nwb_stub/" is used when stub_test=True.
    stub_test :
        If True, write only the first 100 samples of each time series.
    """
    data_dir_path = Path(data_dir_path)
    output_dir_path = Path(output_dir_path)
    if stub_test:
        output_dir_path = output_dir_path / "nwb_stub"
    output_dir_path.mkdir(parents=True, exist_ok=True)

    # Look the session up in the registry before reading any large file, so a session that was
    # not registered fails immediately with a message saying what to add.
    registry = load_session_registry()
    if session_id not in registry["sessions"]:
        raise ValueError(f"Session {session_id} is not registered. Add it under 'sessions' in {SESSIONS_FILE_PATH}.")
    session_info = registry["sessions"][session_id]
    ain_to_region = session_info["ain_to_region"]
    region_names = registry["regions"]
    task_type = session_info["task"]
    timezone = ZoneInfo(registry["timezone"])

    with open(data_dir_path / f"sess_data_{session_id}.pkl", "rb") as f:
        sess_df = pickle.load(f)

    subject_id = int(sess_df["subjid"].iloc[0])
    if subject_id not in registry["subjects"]:
        raise ValueError(
            f"Subject {subject_id} of session {session_id} is not registered. "
            f"Add it under 'subjects' in {SESSIONS_FILE_PATH}."
        )
    subject_metadata = dict(registry["subjects"][subject_id])
    subject_metadata["date_of_birth"] = datetime.datetime.fromisoformat(subject_metadata["date_of_birth"]).replace(
        tzinfo=timezone
    )

    protocol = sess_df["protocol"].iloc[0]
    expected_protocol = registry["tasks"][task_type]["protocol"]
    if protocol != expected_protocol:
        raise ValueError(
            f"Session {session_id} is registered as '{task_type}' (Bpod protocol '{expected_protocol}') but "
            f"sess_data_{session_id}.pkl was recorded with protocol '{protocol}'. "
            f"Correct the session's task in {SESSIONS_FILE_PATH}."
        )

    _fp_yaml = load_dict_from_file(_METADATA_DIR / "fiber_photometry.yaml")
    _video_yaml = load_dict_from_file(_METADATA_DIR / "video.yaml")
    _external_resources_yaml = load_dict_from_file(_METADATA_DIR / "external_resources.yaml")
    iso_streams = _fp_yaml["FiberPhotometry"]["isosbestic_series"]["stream_names"]
    sig_streams = _fp_yaml["FiberPhotometry"]["signal_series"]["stream_names"]

    doric_path = data_dir_path / f"Session_{session_id}.doric"
    sess_data_path = str(data_dir_path / f"sess_data_{session_id}.pkl")
    fp_data_path = str(data_dir_path / f"fp_data_{session_id}.pkl")
    video_path = data_dir_path / f"mov_{session_id}.mp4"
    pose_path = data_dir_path / f"pose_{session_id}.slp"
    source_data = dict(
        Behavior=dict(
            file_path=sess_data_path,
            fp_data_path=fp_data_path,
            configuration_file_path=str(_METADATA_DIR / "bpod_behavior_columns.yaml"),
            hed_file_path=str(_METADATA_DIR / "hed.yaml"),
        ),
    )
    conversion_options = dict()
    # The raw lock-in acquisition is added when the .doric is present. The session start time
    # also comes from this file, so a session without it does not convert at present.
    if doric_path.exists():
        source_data["DoricFPIsosbestic"] = dict(
            file_path=str(doric_path), stream_names=iso_streams, metadata_key="isosbestic_series"
        )
        source_data["DoricFPSignal"] = dict(
            file_path=str(doric_path), stream_names=sig_streams, metadata_key="signal_series"
        )
        conversion_options["DoricFPIsosbestic"] = dict(stub_test=stub_test)
        conversion_options["DoricFPSignal"] = dict(stub_test=stub_test)
    # Spyglass reads the video through the epoch and task table, which span the video's frames.
    if video_path.exists():
        source_data["Video"] = dict(
            file_path=video_path,
            timestamps_file_path=video_path.with_suffix(".doric"),
            metadata_key="behavior_video",
            video_name="BehaviorVideo",
        )
        source_data["Epoch"] = dict(file_path=video_path.with_suffix(".doric"))
    # SLEAP pose estimation of the behavior video. A .slp file stores the video frame number of
    # each pose, not a time. With frames_per_second=1.0 the interface reports those frame numbers
    # as its times, and they are replaced with the Doric-clock frame times after the converter is
    # built (see below).
    if pose_path.exists():
        if not video_path.exists():
            raise ValueError(
                f"{pose_path.name} was found but {video_path.name} was not. The pose estimation is aligned "
                f"with the frame times in {video_path.with_suffix('.doric').name}, so it needs the video files."
            )
        source_data["PoseEstimation"] = dict(file_path=pose_path, frames_per_second=1.0)
    for interface_name, signal_key, meta_key in PROCESSED_SIGNALS:
        source_data[interface_name] = dict(
            file_path=fp_data_path,
            ain_to_region=ain_to_region,
            signal_key=signal_key,
            metadata_key=meta_key,
        )
        conversion_options[interface_name] = dict(stub_test=stub_test, parent_container="processing/ophys")

    # Artifact windows reference the processed series, so this interface needs to resolve
    # each pkl signal key to the series name configured in fiber_photometry.yaml.
    source_data["FiberPhotometryArtifacts"] = dict(
        file_path=fp_data_path,
        ain_to_region=ain_to_region,
        region_names=region_names,
        signal_key_to_metadata_key={signal_key: meta_key for _, signal_key, meta_key in PROCESSED_SIGNALS},
    )

    converter = HanksLabNWBConverter(source_data=source_data)

    # Put the pose estimation on the Doric clock: each pose takes the time of the video frame it
    # was estimated on, from the same mov_{session_id}.doric frame times the video is written with.
    if "PoseEstimation" in source_data:
        (frame_times,) = converter.data_interface_objects["Video"].get_original_timestamps()
        pose_interface = converter.data_interface_objects["PoseEstimation"]
        pose_times = pose_interface.temporal_alignment[pose_interface.metadata_key]
        frame_indices = pose_times.get_times().astype(int)
        if frame_indices.max() >= len(frame_times):
            raise ValueError(
                f"{pose_path.name} has a pose on frame {frame_indices.max()}, but {video_path.name} has "
                f"{len(frame_times)} frames. Check that the .slp file was made from this session's video."
            )
        pose_times.set_times(frame_times[frame_indices])

    metadata = converter.get_metadata()

    session_start_time = metadata["NWBFile"]["session_start_time"]
    if session_start_time.tzinfo is None:
        metadata["NWBFile"]["session_start_time"] = session_start_time.replace(tzinfo=timezone)

    metadata["NWBFile"]["session_id"] = str(session_id)

    # general.yaml holds what every session shares; the task file adds the task-specific text.
    general_metadata = load_dict_from_file(_METADATA_DIR / "general.yaml")
    metadata = dict_deep_update(metadata, general_metadata)
    task_metadata = load_dict_from_file(_METADATA_DIR / f"{task_type}.yaml")
    metadata = dict_deep_update(metadata, task_metadata)
    # camera_id is the ID in the camera's name in video.yaml ("camera_device 0").
    metadata["Tasks"][0]["name"] = protocol
    metadata["Tasks"][0]["camera_id"] = [0]

    metadata = dict_deep_update(metadata, _fp_yaml, append_list=False)
    metadata = dict_deep_update(metadata, _video_yaml)
    # Ontology terms (HERD); run_conversion writes them under /general/external_resources.
    metadata = dict_deep_update(metadata, _external_resources_yaml)
    if "PoseEstimation" in source_data:
        pose_yaml = load_dict_from_file(_METADATA_DIR / "pose_estimation.yaml")
        metadata["Pose"]["PoseEstimations"][pose_interface.metadata_key].update(pose_yaml["PoseEstimation"])

    metadata["Subject"]["subject_id"] = str(subject_id)
    metadata["Subject"].update(subject_metadata)

    with open(data_dir_path / f"fp_data_{session_id}.pkl", "rb") as f:
        fp_data = pickle.load(f)
    patch_fp_metadata_for_session(metadata, ain_to_region, fp_data, region_names)

    nwbfile_path = output_dir_path / f"sub-{subject_id}_ses-{session_id}.nwb"

    converter.run_conversion(
        nwbfile_path=nwbfile_path,
        metadata=metadata,
        conversion_options=conversion_options,
        overwrite=True,
    )
    return nwbfile_path


if __name__ == "__main__":
    session_id = 119247
    data_dir_path = Path("/Users/weian/source_data/hanks-lab/For Catalyst Neuro")
    output_dir_path = Path("/Users/weian/catalystneuro/hanks-lab-to-nwb/nwb_output")
    stub_test = False

    nwbfile_path = session_to_nwb(
        session_id=session_id,
        data_dir_path=data_dir_path,
        output_dir_path=output_dir_path,
        stub_test=stub_test,
    )
    print(nwbfile_path)
