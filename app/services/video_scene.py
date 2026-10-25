import os
import random
import gc
import time
import tempfile
from typing import List, Union
from PIL import Image

from loguru import logger
from moviepy import (
    AudioFileClip,
    VideoFileClip,
    concatenate_videoclips,
)

from app.config import config
from app.models.schema import (
    VideoAspect,
    VideoConcatMode,
    VideoTransitionMode,
)
from app.services.utils import video_effects
from app.services.video_utils import (
    SubClippedVideoClip,
    memory_safe_operation,
    memory_safe_wait,
    close_clip,
    crop_clip_to_target,
    fit_intro_video_to_target,
    fit_intro_image_with_ken_burns,
    fast_brightness_check,
    clear_brightness_cache,
    pre_downscale_video,
    clear_downscale_cache,
)
from app.services.video_target import finalize_video
from moviepy import ImageClip


def _is_file_corruption_error(e: Exception) -> bool:
    msg = str(e).lower()
    keywords = [
        "failed to read the first frame",
        "corrupted",
        "invalid data",
        "invalid file",
        "could not find codec",
        "moov atom not found",
        "truncated",
        "end of file",
        "no video stream",
        "malformed",
        "broken",
    ]
    return any(kw in msg for kw in keywords)


def _get_frame_cover_duration(clip) -> float | None:
    """Return estimated frame coverage (n_frames / fps) of the clip's reader.

    moviepy derives n_frames as int(duration * fps), which can overstate the
    actually decodable frames by one (e.g. 31.02s metadata -> 930 estimated
    but only 929 decodable). Callers must keep a small margin below the
    returned value. Returns None when the info is unavailable.
    """
    try:
        reader = clip.reader
        if reader and reader.n_frames and reader.fps:
            return reader.n_frames / reader.fps
    except Exception as e:
        logger.debug(f"Failed to get frame cover duration: {e}")
    return None


# Safety margin below the estimated frame coverage: rendering beyond the
# actually decodable frames makes moviepy hit EOF and emit a UserWarning.
_FRAME_COVER_MARGIN = 1e-3


def _load_clip_with_retry(file_path: str, start_time: float, end_time: float, max_retries: int = 3, delay: float = 0.5) -> VideoFileClip:
    last_exception = None
    for attempt in range(max_retries):
        clip = None
        try:
            clip = VideoFileClip(file_path)
            _ = clip.get_frame(0)
            # Clamp end_time below the estimated frame coverage to avoid
            # requesting frames past EOF when metadata overstates duration
            frame_cover = _get_frame_cover_duration(clip)
            if frame_cover and end_time is not None:
                safe_end = frame_cover - _FRAME_COVER_MARGIN
                if end_time > safe_end and start_time < safe_end:
                    logger.debug(f"Clamp end_time {end_time:.3f}s to frame cover {safe_end:.3f}s for {file_path}")
                    end_time = safe_end
            subclip = clip.subclipped(start_time, end_time)
            clip = None
            return subclip
        except Exception as e:
            last_exception = e
            logger.warning(f"Failed to load clip (attempt {attempt+1}/{max_retries}): {file_path} - {e}")
            if clip is not None:
                try:
                    clip.close()
                except Exception:
                    pass
            if attempt < max_retries - 1:
                if _is_file_corruption_error(e):
                    logger.error(f"File appears corrupted, skipping retries: {file_path}")
                    raise
                time.sleep(delay * (1.5 ** attempt))
                gc.collect()
    raise last_exception


@memory_safe_operation
def process_scene_videos(
    scene_video_paths: List[str],
    video_aspect: VideoAspect,
    video_concat_mode: VideoConcatMode,
    video_transition_mode: VideoTransitionMode,
    max_clip_duration: int,
    local_video_paths: List[str] = None,
    audio_duration: float = None,
) -> List:
    """
    Process videos for a single scene
    
    Args:
        scene_video_paths: List of video paths for the scene
        video_aspect: Video aspect ratio
        video_concat_mode: Video concatenation mode
        video_transition_mode: Video transition mode
        max_clip_duration: Maximum clip duration
        local_video_paths: List of local video paths
        audio_duration: Target audio duration for early exit optimization
    
    Returns:
        List of processed video clips
    """
    aspect = VideoAspect(video_aspect)
    video_width, video_height = aspect.to_resolution()
    
    logger.debug(f"process_scene_videos - video_aspect: {video_aspect}, width: {video_width}, height: {video_height}")
    
    processed_clips = []
    subclipped_items = []
    
    # Process videos
    for i, video_path in enumerate(scene_video_paths):
        try:
            # Check memory before processing each video
            memory_safe_wait()
            
            clip = VideoFileClip(video_path)
            clip_duration = clip.duration
            clip_w, clip_h = clip.size
            close_clip(clip)
            
            # Fast brightness pre-check: sample tiny grayscale frames via FFmpeg
            # before doing the expensive MoviePy decode+resize pipeline.
            # Each source video is checked once (cached across scenes).
            brightness_threshold = config.video.get("video_brightness_threshold", 0.3)
            source_brightness = fast_brightness_check(video_path, duration=clip_duration)
            if source_brightness < brightness_threshold:
                logger.info(f"Skipping dark source video (brightness: {source_brightness:.3f} < {brightness_threshold}): {os.path.basename(video_path)}")
                continue
            
            # Pre-downscale: create a cached target-resolution copy of 4K sources
            # on first use. Subsequent scenes load the smaller file directly,
            # making crop_clip_to_target a no-op (dimensions already match).
            downscaled_path = pre_downscale_video(video_path, video_width, video_height)
            if downscaled_path != video_path:
                video_path = downscaled_path
                # Re-read dimensions from the downscaled file
                ds_clip = VideoFileClip(video_path)
                clip_duration = ds_clip.duration
                clip_w, clip_h = ds_clip.size
                close_clip(ds_clip)
            
            start_time = 0

            while start_time < clip_duration:
                end_time = min(start_time + max_clip_duration, clip_duration)            
                subclip = SubClippedVideoClip(file_path= video_path, start_time=start_time, end_time=end_time, width=clip_w, height=clip_h)
                subclipped_items.append(subclip)
                
                start_time = end_time    
                if video_concat_mode.value == VideoConcatMode.sequential.value:
                    break
        except Exception as e:
            logger.error(f"failed to process video file {video_path}: {str(e)}")
            # Release memory in case of error
            gc.collect()
            continue

    # Apply concat mode to scene's video clips
    if video_concat_mode.value == VideoConcatMode.random.value:
        random.shuffle(subclipped_items)
    
    # Process subclips
    for i, subclipped_item in enumerate(subclipped_items):
        try:
            # Check memory before processing each subclip
            memory_safe_wait()
            
            clip = _load_clip_with_retry(subclipped_item.file_path, subclipped_item.start_time, subclipped_item.end_time)
            clip_duration = clip.duration
            
            # Resize if needed
            clip_w, clip_h = clip.size
            if clip_w != video_width or clip_h != video_height:
                clip_ratio = clip.w / clip.h
                video_ratio = video_width / video_height
                
                # Use unified crop function
                is_local = local_video_paths and subclipped_item.file_path in local_video_paths
                if is_local:
                    max_scale = 5.0  # Allow up to 500% upscaling for local materials
                    logger.debug(f"Processing LOCAL clip {i}: {subclipped_item.file_path}, target: {video_width}x{video_height}, max_scale: {max_scale}")
                else:
                    max_scale = 1.5 if video_aspect == VideoAspect.portrait_3_4 else 1.10
                    logger.debug(f"Processing ONLINE clip {i}: {subclipped_item.file_path}, target: {video_width}x{video_height}, max_scale: {max_scale}")
                
                # Check memory before crop
                memory_safe_wait()
                
                old_clip = clip
                clip = crop_clip_to_target(clip, video_width, video_height, max_scale=max_scale)
                
                # Close old clip to release memory
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
                
                if clip is None:
                    if local_video_paths and subclipped_item.file_path in local_video_paths:
                        logger.warning(f"Local clip {i+1} could not be processed even with relaxed quality constraints, skipping")
                    else:
                        logger.warning(f"Online clip {i+1} could not be processed within quality constraints, skipping")
                    continue
            
            # Apply transitions
            shuffle_side = random.choice(["left", "right", "top", "bottom"])
            if video_transition_mode and video_transition_mode.value == VideoTransitionMode.none.value:
                clip = clip
            elif video_transition_mode and video_transition_mode.value == VideoTransitionMode.fade_in.value:
                old_clip = clip
                clip = video_effects.fadein_transition(clip,1)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            elif video_transition_mode and video_transition_mode.value == VideoTransitionMode.fade_out.value:
                old_clip = clip
                clip = video_effects.fadeout_transition(clip,1)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            elif video_transition_mode and video_transition_mode.value == VideoTransitionMode.slide_in.value:
                old_clip = clip
                clip = video_effects.slidein_transition(clip,1, shuffle_side)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            elif video_transition_mode and video_transition_mode.value == VideoTransitionMode.slide_out.value:
                old_clip = clip
                clip = video_effects.slideout_transition(clip,1, shuffle_side)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            elif video_transition_mode and video_transition_mode.value == VideoTransitionMode.shuffle.value:
                transition_funcs = [
                    lambda c: video_effects.fadein_transition(c,1),
                    lambda c: video_effects.fadeout_transition(c,1),
                    lambda c: video_effects.slidein_transition(c,1, shuffle_side),
                    lambda c: video_effects.slideout_transition(c,1, shuffle_side),
                ]
                shuffle_transition = random.choice(transition_funcs)
                old_clip = clip
                clip = shuffle_transition(clip)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")

            # Check brightness and filter out dark videos
            brightness_threshold = config.video.get("video_brightness_threshold", 0.3)
            try:
                brightness = video_effects.detect_brightness(clip)
                logger.debug(f"Clip brightness: {brightness:.3f}, threshold: {brightness_threshold}")
                
                if brightness < brightness_threshold:
                    logger.warning(f"Skipping dark video clip (brightness: {brightness:.3f} < {brightness_threshold})")
                    close_clip(clip)
                    continue
            except Exception as e:
                logger.debug(f"Error detecting brightness: {e}, continuing with clip")
            
            # Apply brightness and contrast enhancement
            brightness_factor = config.video.get("video_brightness", 1.0)
            contrast_factor = config.video.get("video_contrast", 1.0)
            
            if brightness_factor != 1.0:
                old_clip = clip
                clip = video_effects.brightness_enhance(clip, brightness_factor)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            
            if contrast_factor != 1.0:
                old_clip = clip
                clip = video_effects.contrast_enhance(clip, contrast_factor)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")

            if clip.duration > max_clip_duration:
                old_clip = clip
                clip = clip.subclipped(0, max_clip_duration)
                try:
                    if old_clip is not clip:
                        close_clip(old_clip)
                except Exception as e:
                    logger.debug(f"Error closing old clip: {e}")
            
            # Check memory before adding to processed clips
            memory_safe_wait()
            
            # Track source path for local material usage tracking
            clip.source_path = subclipped_item.file_path
            processed_clips.append(clip)
            
            # Early exit: stop processing if we have enough duration
            if audio_duration is not None:
                accumulated = sum(c.duration for c in processed_clips)
                if accumulated >= audio_duration:
                    logger.debug(f"Early exit: accumulated {accumulated:.1f}s >= audio {audio_duration:.1f}s, stopping clip processing")
                    break
            
            # Release memory more frequently
            if len(processed_clips) % 3 == 0:
                logger.debug(f"Releasing memory after processing {len(processed_clips)} clips")
                gc.collect()
                
        except Exception as e:
            logger.error(f"failed to process clip {i+1}: {str(e)}")
            # Release memory in case of error
            gc.collect()
            continue
    
    # Final memory cleanup
    gc.collect()
    return processed_clips

def combine_scene_clips(
    scene_clips: List,
    audio_duration: float,
) -> tuple:
    """
    Combine clips for a single scene, handling duration matching
    
    Args:
        scene_clips: List of processed clips for the scene
        audio_duration: Target audio duration
    
    Returns:
        Tuple of (processed_clips, used_source_paths) where used_source_paths is a list of source paths actually used
    """
    processed_clips = []
    used_source_paths = []
    video_duration = 0
    
    # Calculate total duration of provided clips
    total_clips_duration = sum(clip.duration for clip in scene_clips)
    
    # If total duration is already enough, use them
    if total_clips_duration >= audio_duration:
        logger.info(f"Total clips duration ({total_clips_duration:.2f}s) is already enough for audio duration ({audio_duration:.2f}s), no looping needed")
        # Add clips until reaching audio duration
        for i, clip in enumerate(scene_clips):
            # Track source path for local material usage tracking
            source_path = getattr(clip, 'source_path', None)
            
            # Check if adding this clip would exceed audio duration
            if video_duration + clip.duration > audio_duration:
                # Trim the clip to fit exactly
                remaining_duration = audio_duration - video_duration
                if remaining_duration > 0:
                    # If remaining duration is less than 1 second, use last frame of previous clip as still image
                    if remaining_duration < 1.0 and i > 0:
                        logger.info(f"Last clip would be {remaining_duration:.2f}s (< 1s), using still frame from previous clip to avoid visual flash")
                        # Get the last frame from the previous clip
                        prev_clip = processed_clips[-1]
                        last_frame = prev_clip.to_ImageClip()
                        last_frame = last_frame.with_duration(remaining_duration)
                        # Copy source_path from previous clip for tracking
                        last_frame.source_path = used_source_paths[-1]
                        processed_clips.append(last_frame)
                        used_source_paths.append(used_source_paths[-1])
                        video_duration = audio_duration
                    else:
                        logger.info(f"Trimming last clip from {clip.duration:.2f}s to {remaining_duration:.2f}s to match audio duration")
                        clip = clip.subclipped(0, remaining_duration)
                        if source_path:
                            clip.source_path = source_path
                        used_source_paths.append(source_path)
                        processed_clips.append(clip)
                        video_duration = audio_duration
                break
            used_source_paths.append(source_path)
            processed_clips.append(clip)
            video_duration += clip.duration
            
            # Release memory periodically
            if len(processed_clips) % 10 == 0:
                gc.collect()
        return processed_clips, used_source_paths
    
    # Add clips from the scene
    for i, clip in enumerate(scene_clips):
        # Track source path for local material usage tracking
        source_path = getattr(clip, 'source_path', None)
        
        # Check if adding this clip would exceed audio duration
        if video_duration + clip.duration > audio_duration:
            # Trim the clip to fit exactly
            remaining_duration = audio_duration - video_duration
            if remaining_duration > 0:
                # If remaining duration is less than 1 second, use last frame of previous clip as still image
                if remaining_duration < 1.0 and i > 0:
                    logger.info(f"Last clip would be {remaining_duration:.2f}s (< 1s), using still frame from previous clip to avoid visual flash")
                    # Get the last frame from the previous clip
                    prev_clip = processed_clips[-1]
                    last_frame = prev_clip.to_ImageClip()
                    last_frame = last_frame.with_duration(remaining_duration)
                    # Copy source_path from previous clip for tracking
                    last_frame.source_path = used_source_paths[-1]
                    processed_clips.append(last_frame)
                    used_source_paths.append(used_source_paths[-1])
                    video_duration = audio_duration
                else:
                    logger.info(f"Trimming last clip from {clip.duration:.2f}s to {remaining_duration:.2f}s to match audio duration")
                    clip = clip.subclipped(0, remaining_duration)
                    if source_path:
                        clip.source_path = source_path
                    used_source_paths.append(source_path)
                    processed_clips.append(clip)
                    video_duration = audio_duration
            break
        used_source_paths.append(source_path)
        processed_clips.append(clip)
        video_duration += clip.duration
        
        # Release memory periodically
        if len(processed_clips) % 10 == 0:
            gc.collect()
    
    # Loop if needed to match audio duration
    if video_duration < audio_duration:
        logger.warning(f"video duration ({video_duration:.2f}s) is shorter than audio duration ({audio_duration:.2f}s), looping clips to match audio length.")
        base_duration = video_duration
        if base_duration <= 0:
            logger.error(f"video duration is zero or negative ({video_duration:.2f}s), cannot loop clips")
            return [], []
        num_loops = int(audio_duration / base_duration) + 1
        logger.info(f"Need {num_loops} loops to match audio duration")
        
        # Only keep base clips in memory and reuse them
        base_clips = processed_clips.copy()
        base_source_paths = used_source_paths.copy()
        for i in range(num_loops - 1):
            for j, clip in enumerate(base_clips):
                if video_duration >= audio_duration:
                    break
                # Reuse clip without copying source_path (it already has it)
                processed_clips.append(clip)
                used_source_paths.append(base_source_paths[j])
                video_duration += clip.duration
                # Release memory periodically
                if len(processed_clips) % 10 == 0:
                    gc.collect()
        logger.info(f"video duration: {video_duration:.2f}s, audio duration: {audio_duration:.2f}s, looped {len(processed_clips)-len(base_clips)} clips")
        # Force garbage collection after loop
        gc.collect()
    
    return processed_clips, used_source_paths


def combine_early_scenes(
    scene_clips_list: List[List],
    audio_duration: float,
) -> List:
    """
    Combine multiple scenes while maintaining scene order
    
    Args:
        scene_clips_list: List of processed clips for each scene
        audio_duration: Target audio duration
    
    Returns:
        List of clips ready for final concatenation
    """
    processed_clips = []
    video_duration = 0
    
    # Add clips from each scene in order
    for scene_index, scene_clips in enumerate(scene_clips_list):
        logger.info(f"Adding clips from scene {scene_index + 1}")
        for clip in scene_clips:
            if video_duration > audio_duration:
                break
            processed_clips.append(clip)
            video_duration += clip.duration
            
            # Release memory periodically
            if len(processed_clips) % 10 == 0:
                gc.collect()
    
    # Loop if needed to match audio duration
    if video_duration < audio_duration:
        logger.warning(f"video duration ({video_duration:.2f}s) is shorter than audio duration ({audio_duration:.2f}s), looping clips to match audio length.")
        base_duration = video_duration
        if base_duration <= 0:
            logger.error(f"video duration is zero or negative ({video_duration:.2f}s), cannot loop clips")
            return []
        num_loops = int(audio_duration / base_duration) + 1
        logger.info(f"Need {num_loops} loops to match audio duration")
        
        # Only keep base clips in memory and reuse them
        base_clips = processed_clips.copy()
        for i in range(num_loops - 1):
            for clip in base_clips:
                if video_duration >= audio_duration:
                    break
                processed_clips.append(clip)
                video_duration += clip.duration
                # Release memory periodically
                if len(processed_clips) % 10 == 0:
                    gc.collect()
        logger.info(f"video duration: {video_duration:.2f}s, audio duration: {audio_duration:.2f}s, looped {len(processed_clips)-len(base_clips)} clips")
        # Force garbage collection after loop
        gc.collect()
    
    return processed_clips


def _clamp_intro_offset(offset, clip_duration: float) -> float:
    try:
        offset = float(offset or 0)
    except (TypeError, ValueError):
        offset = 0.0
    if offset < 0:
        logger.warning(f"intro_start_offset {offset} is negative, clamping to 0")
        offset = 0.0
    max_start = max(0.0, float(clip_duration or 0) - 0.5)
    if offset > max_start:
        logger.warning(f"intro_start_offset {offset:.2f}s exceeds usable range, clamping to {max_start:.2f}s")
        offset = max_start
    return offset


def build_scene_video(
    combined_video_path: str,
    video_paths: List[str],
    audio_file: str,
    video_aspect: Union[str, VideoAspect] = VideoAspect.portrait,
    video_concat_mode: VideoConcatMode = VideoConcatMode.sequential,
    video_transition_mode: VideoTransitionMode = None,
    max_clip_duration: int = 5,
    threads: int = 2,
    scene_info: str = None,
    local_video_paths: List[str] = None,
    intro_video_path: str = None,
    intro_duration: int = 10,
    intro_video_cover_full: bool = False,
    intro_start_offset: float = 0.0,
) -> str:
    # Ensure video_aspect is a valid VideoAspect enum
    if video_aspect is None:
        video_aspect = VideoAspect.portrait
    elif isinstance(video_aspect, str):
        try:
            video_aspect = VideoAspect(video_aspect)
        except ValueError:
            logger.warning(f"Invalid video aspect '{video_aspect}', defaulting to 9:16")
            video_aspect = VideoAspect.portrait
    
    # For 3:4 aspect ratio, we output 9:16 video with pillarboxing
    # This ensures the video fits mobile screens while maintaining 3:4 content area
    is_pillarbox_mode = video_aspect == VideoAspect.portrait_3_4
    
    if is_pillarbox_mode:
        logger.info(f"3:4 aspect ratio selected - outputting as 9:16 with pillarboxing")
    
    logger.debug(f"build_scene_video - Using aspect ratio: {video_aspect.value}")
    
    # Handle audio_file being None (scene videos already contain audio)
    if audio_file:
        audio_clip = AudioFileClip(audio_file)
        audio_duration = audio_clip.duration
        logger.info(f"audio duration: {audio_duration} seconds")
        # Close audio_clip immediately after getting duration, we'll reopen it later if needed
        close_clip(audio_clip)
        audio_clip = None
    else:
        # Calculate total video duration from scene videos
        audio_duration = 0
        for video_path in video_paths:
            try:
                clip = VideoFileClip(video_path)
                audio_duration += clip.duration
                close_clip(clip)
            except Exception as e:
                logger.error(f"Failed to get duration for {video_path}: {e}")
        logger.info(f"Total video duration: {audio_duration} seconds")
    
    output_dir = os.path.dirname(combined_video_path)

    # Process intro video separately if provided
    intro_clips = []
    temp_gif_path = None
    logger.info(f"build_scene_video - intro_video_path received: {intro_video_path}")
    total_intro_duration = 0
    has_enough_intro = False
    
    if intro_video_path:
        # Check if intro video exists
        if os.path.exists(intro_video_path):
            logger.info(f"Found intro video: {intro_video_path}")
            # Process intro video
            try:
                # Check if intro video is actually an image
                temp_jpg_path = None
                intro_path_lower = intro_video_path.lower()
                intro_source_path = intro_video_path
                # Detect animated WebP so it keeps its animation instead of showing only the first frame
                is_animated_webp = False
                if intro_path_lower.endswith('.webp'):
                    try:
                        with Image.open(intro_video_path) as webp_img:
                            is_animated_webp = bool(getattr(webp_img, 'is_animated', False))
                        logger.info(f"WebP intro detected as {'animated' if is_animated_webp else 'static'}: {intro_video_path}")
                    except Exception as e:
                        logger.warning(f"Failed to detect animated WebP, treating as static image: {e}")
                    if is_animated_webp:
                        # ffmpeg cannot decode animated WebP (skips ANIM/ANMF chunks),
                        # convert it to a temporary animated GIF first
                        try:
                            temp_fd, temp_gif_path = tempfile.mkstemp(suffix='.gif')
                            os.close(temp_fd)
                            gif_frames = []
                            frame_durations = []
                            with Image.open(intro_video_path) as anim_img:
                                for frame_idx in range(anim_img.n_frames):
                                    anim_img.seek(frame_idx)
                                    gif_frames.append(anim_img.convert('RGB'))
                                    frame_durations.append(int(anim_img.info.get('duration') or 100))
                            gif_frames[0].save(
                                temp_gif_path, save_all=True, append_images=gif_frames[1:],
                                duration=frame_durations, loop=0,
                            )
                            intro_source_path = temp_gif_path
                            logger.info(f"Converted animated WebP to temporary GIF: {temp_gif_path} ({len(gif_frames)} frames)")
                        except Exception as e:
                            logger.error(f"Failed to convert animated WebP to GIF, falling back to first frame: {e}")
                            intro_source_path = intro_video_path
                            is_animated_webp = False
                if intro_path_lower.endswith(('.png', '.jpg', '.jpeg', '.bmp', '.webp')) and not is_animated_webp:
                    # Handle static images with specified duration
                    logger.info(f"Processing image as intro video with duration: {intro_duration:.1f}s")
                    
                    # If it's a PNG/WebP, convert to a temporary JPG first to avoid issues
                    processed_image_path = intro_video_path
                    if intro_path_lower.endswith(('.png', '.webp')):
                        try:
                            # Open the PNG image
                            with Image.open(intro_video_path) as img:
                                # Convert to RGB (JPG doesn't support alpha)
                                if img.mode in ('RGBA', 'P'):
                                    img = img.convert('RGB')
                                # Create a temporary JPG file
                                temp_fd, temp_jpg_path = tempfile.mkstemp(suffix='.jpg')
                                os.close(temp_fd)  # Close the file descriptor since we just need the path
                                # Save as JPG with high quality
                                img.save(temp_jpg_path, 'JPEG', quality=95)
                                processed_image_path = temp_jpg_path
                                logger.info(f"Converted PNG/WebP intro to temporary JPG: {temp_jpg_path}")
                        except Exception as e:
                            logger.error(f"Failed to convert PNG/WebP to JPG, using original file: {e}")
                            processed_image_path = intro_video_path
                    
                    if intro_video_cover_full:
                        clip_duration = audio_duration
                    else:
                        clip_duration = intro_duration

                    aspect = VideoAspect(video_aspect)
                    video_width, video_height = aspect.to_resolution()

                    logger.debug(f"Intro video processing - video_aspect input: {video_aspect}")
                    logger.debug(f"Intro video processing - VideoAspect enum: {aspect}")
                    logger.debug(f"Intro video processing - Resolution: {video_width}x{video_height}")

                    # Get intro video background configuration
                    intro_bg_type = config.video.get("intro_video_bg_type", "solid")
                    intro_bg_blur = config.video.get("intro_video_bg_blur", 15)
                    intro_bg_color = config.video.get("intro_video_bg_color", "black")

                    # Apply Ken Burns animation for static images if enabled
                    intro_image_animation = config.video.get("intro_image_animation_enabled", True)
                    if intro_image_animation:
                        zoom_amount = config.video.get("intro_image_zoom_amount", 0.03)
                        clip = fit_intro_image_with_ken_burns(
                            processed_image_path, video_width, video_height, clip_duration,
                            bg_color_str=intro_bg_color, bg_type=intro_bg_type,
                            blur_radius=intro_bg_blur, zoom_amount=zoom_amount,
                        )
                    else:
                        clip = ImageClip(processed_image_path).with_duration(clip_duration)
                        clip = fit_intro_video_to_target(clip, video_width, video_height,
                            bg_color_str=intro_bg_color, bg_type=intro_bg_type,
                            blur_radius=intro_bg_blur)

                    brightness_factor = config.video.get("video_brightness", 1.0)
                    contrast_factor = config.video.get("video_contrast", 1.0)

                    if brightness_factor != 1.0:
                        clip = video_effects.brightness_enhance(clip, brightness_factor)

                    if contrast_factor != 1.0:
                        clip = video_effects.contrast_enhance(clip, contrast_factor)

                    intro_clips.append(clip)
                    total_intro_duration = clip_duration
                    logger.info(f"Image intro video processed: {intro_video_path} (duration: {clip_duration:.1f}s)")
                elif intro_path_lower.endswith('.gif') or is_animated_webp:
                    # Handle animated GIF/WebP as video
                    logger.info(f"Processing animated GIF/WebP as intro video")
                    
                    clip = VideoFileClip(intro_source_path)
                    clip_duration = clip.duration
                    clip_w, clip_h = clip.size
                    
                    start_time = _clamp_intro_offset(intro_start_offset, clip_duration)
                    if intro_video_cover_full:
                        if start_time > 0:
                            clip = clip.subclipped(start_time, clip_duration)
                    elif clip_duration - start_time > intro_duration:
                        clip = clip.subclipped(start_time, start_time + intro_duration)
                    elif start_time > 0:
                        clip = clip.subclipped(start_time, clip_duration)
                    clip_duration = clip.duration
                    
                    aspect = VideoAspect(video_aspect)
                    video_width, video_height = aspect.to_resolution()
                    
                    logger.debug(f"Intro video processing - video_aspect input: {video_aspect}")
                    logger.debug(f"Intro video processing - VideoAspect enum: {aspect}")
                    logger.debug(f"Intro video processing - Resolution: {video_width}x{video_height}")
                    
                    # Get intro video background configuration
                    intro_bg_type = config.video.get("intro_video_bg_type", "solid")
                    intro_bg_blur = config.video.get("intro_video_bg_blur", 15)
                    intro_bg_color = config.video.get("intro_video_bg_color", "black")
                    
                    clip = fit_intro_video_to_target(clip, video_width, video_height, bg_color_str=intro_bg_color, bg_type=intro_bg_type, blur_radius=intro_bg_blur)
                    
                    brightness_factor = config.video.get("video_brightness", 1.0)
                    contrast_factor = config.video.get("video_contrast", 1.0)
                    
                    if brightness_factor != 1.0:
                        clip = video_effects.brightness_enhance(clip, brightness_factor)
                    
                    if contrast_factor != 1.0:
                        clip = video_effects.contrast_enhance(clip, contrast_factor)
                    
                    intro_clips.append(clip)
                    total_intro_duration = clip_duration
                    logger.info(f"Animated GIF/WebP intro video processed: {intro_video_path} (duration: {clip_duration:.1f}s)")
                else:
                    clip = VideoFileClip(intro_video_path)
                    clip_duration = clip.duration
                    clip_w, clip_h = clip.size
                    # Clamp duration below the estimated frame coverage to avoid
                    # requesting frames past EOF when metadata overstates duration
                    frame_cover = _get_frame_cover_duration(clip)
                    close_clip(clip)

                    if frame_cover and clip_duration:
                        safe_duration = frame_cover - _FRAME_COVER_MARGIN
                        if clip_duration > safe_duration:
                            logger.debug(f"Clamp intro duration {clip_duration:.3f}s to frame cover {safe_duration:.3f}s for {intro_video_path}")
                            clip_duration = safe_duration

                    start_time = _clamp_intro_offset(intro_start_offset, clip_duration)
                    if intro_video_cover_full:
                        end_time = clip_duration
                    else:
                        end_time = min(start_time + intro_duration, clip_duration)
                    subclip = SubClippedVideoClip(file_path=intro_video_path, start_time=start_time, end_time=end_time, width=clip_w, height=clip_h)
                    
                    aspect = VideoAspect(video_aspect)
                    video_width, video_height = aspect.to_resolution()
                    
                    clip = VideoFileClip(subclip.file_path).subclipped(subclip.start_time, subclip.end_time)
                    
                    # Use fit_intro_video_to_target for intro videos - always scale to fit without cropping
                    # Get intro video background configuration
                    intro_bg_type = config.video.get("intro_video_bg_type", "solid")
                    intro_bg_blur = config.video.get("intro_video_bg_blur", 15)
                    intro_bg_color = config.video.get("intro_video_bg_color", "black")
                    
                    clip = fit_intro_video_to_target(clip, video_width, video_height, bg_color_str=intro_bg_color, bg_type=intro_bg_type, blur_radius=intro_bg_blur)
                    
                    brightness_factor = config.video.get("video_brightness", 1.0)
                    contrast_factor = config.video.get("video_contrast", 1.0)
                    
                    if brightness_factor != 1.0:
                        clip = video_effects.brightness_enhance(clip, brightness_factor)
                    
                    if contrast_factor != 1.0:
                        clip = video_effects.contrast_enhance(clip, contrast_factor)
                    
                    intro_clips.append(clip)
                    total_intro_duration = clip.duration
                    logger.info(f"Video intro processed: {intro_video_path}")
            except Exception as e:
                logger.error(f"Failed to process intro video: {str(e)}")
            finally:
                # Clean up temporary JPG file if we created one
                if temp_jpg_path and os.path.exists(temp_jpg_path):
                    try:
                        os.remove(temp_jpg_path)
                        logger.info(f"Cleaned up temporary JPG: {temp_jpg_path}")
                    except Exception as e:
                        logger.warning(f"Failed to clean up temporary JPG: {e}")
            
            # Remove intro video from regular video paths if it exists
            normalized_intro_path = os.path.abspath(intro_video_path)
            video_paths = [path for path in video_paths if os.path.abspath(path) != normalized_intro_path]
        else:
            logger.warning(f"Intro video path does not exist: {intro_video_path}")
    else:
        logger.info("No intro video provided")
    
    # Check if intro duration is enough to cover audio duration
    if intro_video_cover_full and intro_clips:
        logger.info(f"Intro video cover full scene mode: intro will fill {audio_duration:.2f}s")
        all_clips = intro_clips
        has_enough_intro = True
    elif intro_clips and total_intro_duration >= audio_duration:
        logger.info(f"Intro video duration ({total_intro_duration:.2f}s) is enough to cover audio duration ({audio_duration:.2f}s). Only using intro video.")
        
        # Trim intro video if it exceeds audio duration
        if total_intro_duration > audio_duration:
            intro_clip = intro_clips[0]
            remaining_duration = audio_duration
            if remaining_duration > 0:
                logger.info(f"Trimming intro video from {intro_clip.duration:.2f}s to {remaining_duration:.2f}s to match audio duration")
                trimmed_clip = intro_clip.subclipped(0, remaining_duration)
                intro_clips = [trimmed_clip]
                total_intro_duration = audio_duration
                logger.info(f"Intro video trimmed, new duration: {total_intro_duration:.2f}s")
        
        all_clips = intro_clips
        has_enough_intro = True
    else:
        # Process regular videos as a single scene
        scene_clips = process_scene_videos(
            scene_video_paths=video_paths,
            video_aspect=video_aspect,
            video_concat_mode=video_concat_mode,
            video_transition_mode=video_transition_mode,
            max_clip_duration=max_clip_duration,
            local_video_paths=local_video_paths,
            audio_duration=audio_duration
        )
        
        # Combine intro clips with scene clips
        all_clips = intro_clips + scene_clips
    
    # Check if we have any processed clips
    if not all_clips:
        logger.error("No video clips were successfully processed")
        if temp_gif_path and os.path.exists(temp_gif_path):
            try:
                os.remove(temp_gif_path)
                logger.info(f"Cleaned up temporary GIF: {temp_gif_path}")
            except Exception as e:
                logger.warning(f"Failed to clean up temporary GIF: {e}")
        return None, []
    
    # Combine clips to match audio duration
    processed_clips, used_source_paths = combine_scene_clips(
        scene_clips=all_clips,
        audio_duration=audio_duration
    )
    
    # Filter used_source_paths to only include local materials (from local_video_paths)
    used_local_paths = []
    if local_video_paths:
        for source_path in used_source_paths:
            if source_path and source_path in local_video_paths:
                used_local_paths.append(source_path)
    
    logger.info(f"Local materials actually used: {len(used_local_paths)} out of {len(local_video_paths) if local_video_paths else 0}")
    
    # Finalize video
    result = finalize_video(
        processed_clips=processed_clips,
        combined_video_path=combined_video_path,
        audio_file=audio_file,
        threads=threads
    )

    # Clean up temporary animated WebP GIF (clips are closed by finalize_video)
    if temp_gif_path and os.path.exists(temp_gif_path):
        try:
            os.remove(temp_gif_path)
            logger.info(f"Cleaned up temporary GIF: {temp_gif_path}")
        except Exception as e:
            logger.warning(f"Failed to clean up temporary GIF: {e}")
    
    # Return both the result and the used local paths for tracking
    return result, used_local_paths
