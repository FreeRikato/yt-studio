import datetime
import os
import sys
import json
import tempfile
import warnings
import threading
import time
from typing import Optional
from sqlmodel import SQLModel, Field, create_engine, Session
import whisper
import yt_dlp
from alembic.config import Config
from alembic import command

# Suppress whisper warnings
warnings.filterwarnings("ignore", category=UserWarning, module="whisper")


def send_progress(status: str, message: str, progress: int = 0, data: dict = None):
    """Send progress update as JSON to stdout for Express app to consume."""
    output = {
        "type": "progress",
        "status": status,
        "message": message,
        "progress": progress,
    }
    if data:
        output["data"] = data
    print(json.dumps(output), flush=True)


def send_result(success: bool, transcription: str = None, language: str = None, error: str = None, filepath: str = None):
    """Send final result as JSON to stdout."""
    output = {
        "type": "result",
        "success": success,
    }
    if success:
        output["transcription"] = transcription
        output["language"] = language
        output["filepath"] = filepath
    else:
        output["error"] = error
    print(json.dumps(output), flush=True)


class Transcription(SQLModel, table=True):
    __table_args__ = {'extend_existing': True}

    id: Optional[int] = Field(primary_key=True, index=True)
    audio_file_url: str = Field(default="")
    language: str = Field(default="en")
    transcription: str = Field(default="")
    created_at: datetime.datetime = Field(default=datetime.datetime.now(), nullable=False)


def download_audio(url: str) -> str:
    """Download the audio from the given URL to temp directory and return the filename."""
    # Use system temp directory which is automatically cleaned up on macOS
    temp_dir = tempfile.gettempdir()

    ydl_opts = {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "outtmpl": os.path.join(temp_dir, "%(title)s [%(id)s].%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        # Get info about the video
        info = ydl.extract_info(url, download=True)
        # Prepare filename
        base_filename = ydl.prepare_filename(info)
        # Get audio filename
        audio_filename = base_filename.rsplit(".", 1)[0] + ".mp3"

    # Return audio filename
    return audio_filename


def transcribe_audio_with_model(model, audio_file: str) -> tuple[str, str]:
    """Transcribe the audio from the given file and return (language, transcription)."""
    # Load audio and detect language
    audio = whisper.load_audio(audio_file)
    audio = whisper.pad_or_trim(audio)
    mel = whisper.log_mel_spectrogram(audio).to(model.device)
    _, probs = model.detect_language(mel)
    language = max(probs, key=probs.get)

    # Calculate audio duration for progress estimation
    audio_full = whisper.load_audio(audio_file)
    duration_seconds = len(audio_full) / whisper.audio.SAMPLE_RATE

    # Progress tracking
    transcription_done = threading.Event()
    start_time = time.time()

    def progress_updater():
        """Update progress based on estimated time."""
        # Whisper base model processes at roughly 0.1x realtime on CPU
        # This means 60 seconds of audio takes ~6 seconds to transcribe
        estimated_processing_time = duration_seconds / 10

        while not transcription_done.is_set():
            elapsed = time.time() - start_time
            # Progress from 20% to 90% during transcription
            progress_percent = min(90, 20 + int((elapsed / estimated_processing_time) * 70))

            # Calculate time remaining
            remaining = max(0, estimated_processing_time - elapsed)
            mins, secs = divmod(int(remaining), 60)
            time_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"

            send_progress("transcribing", f"Transcribing audio ({int(duration_seconds)}s) - ~{time_str} remaining", progress_percent)
            time.sleep(3)  # Update every 3 seconds

    # Start progress updater thread
    progress_thread = threading.Thread(target=progress_updater, daemon=True)
    progress_thread.start()

    try:
        # Transcribe audio
        result = model.transcribe(
            audio_file,
            language=language,
            verbose=False
        )
    finally:
        # Stop progress updates
        transcription_done.set()
        progress_thread.join(timeout=1)

    return language, result["text"]


def get_video_id_from_url(url: str) -> str:
    """Extract video ID from YouTube URL."""
    import re

    # Match various YouTube URL formats
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',
        r'(?:embed\/)([0-9A-Za-z_-]{11})',
        r'(?:watch\?v=)([0-9A-Za-z_-]{11})'
    ]

    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)

    return "unknown"


def get_transcript_filepath_from_url(url: str) -> str:
    """Generate transcript file path from URL."""
    transcript_dir = "transcript"
    video_id = get_video_id_from_url(url)
    # Use video ID for consistent filename
    transcription_filename = f"{video_id}_transcription.txt"
    return os.path.join(transcript_dir, transcription_filename)


def save_transcription(transcription: str, url: str) -> str:
    """Save the transcription to a file in transcript/ directory."""
    # Create transcript directory if it doesn't exist
    transcript_dir = "transcript"
    os.makedirs(transcript_dir, exist_ok=True)

    # Generate transcript file path from URL
    transcription_file = get_transcript_filepath_from_url(url)

    with open(transcription_file, "w") as f:
        f.write(transcription)

    return transcription_file


def ensure_transcript_file_exists(transcription: str, url: str) -> str:
    """Ensure transcript file exists in transcript/ directory, create if missing."""
    transcription_file = get_transcript_filepath_from_url(url)

    if not os.path.exists(transcription_file):
        # Create transcript directory if it doesn't exist
        os.makedirs("transcript", exist_ok=True)
        with open(transcription_file, "w") as f:
            f.write(transcription)

    return transcription_file

def save_transcription_to_database(
    session: Session, url: str, language: str, transcription: str
) -> Transcription:
    """Save the transcription to the database."""
    transcription_record = Transcription(
        audio_file_url=url, language=language, transcription=transcription
    )
    session.add(transcription_record)
    session.commit()
    session.refresh(transcription_record)
    return transcription_record


def get_transcription_from_database(
    session: Session, url: str
) -> Optional[Transcription]:
    """Get transcription from database by URL if it exists."""
    from sqlmodel import select

    statement = select(Transcription).where(Transcription.audio_file_url == url)
    result = session.exec(statement).first()
    return result


def ensure_database_exists():
    """Check if database exists and has tables. If not, create them."""
    db_path = "yt_studio.db"
    DATABASE_URL = "sqlite:///yt_studio.db"

    # Check if database file exists and has tables
    needs_initialization = False

    if not os.path.exists(db_path):
        needs_initialization = True
    else:
        # Check if tables exist
        import sqlite3
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='transcription'")
        if not cursor.fetchone():
            needs_initialization = True
        conn.close()

    if needs_initialization:
        # Create tables using SQLModel
        from sqlmodel import create_engine, SQLModel as SQLModelBase
        engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

        # Suppress stdout during table creation
        from io import StringIO
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        sys.stdout = StringIO()
        sys.stderr = StringIO()
        try:
            SQLModelBase.metadata.create_all(engine)
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr


def ensure_transcript_directory():
    """Ensure transcript directory exists."""
    transcript_dir = "transcript"
    if not os.path.exists(transcript_dir):
        os.makedirs(transcript_dir, exist_ok=True)


def get_or_create_transcription(url: str) -> tuple[str, str, str]:
    """Get transcription from database or create new one. Returns (transcription, language, filepath)."""
    # Ensure database and transcript directory exist
    send_progress("initializing", "Initializing database and directories", 2)
    ensure_database_exists()
    ensure_transcript_directory()

    # Database setup
    DATABASE_URL = "sqlite:///yt_studio.db"
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

    try:
        with Session(engine) as session:
            # Check if transcription already exists in database
            send_progress("checking", "Checking for cached transcription", 5)
            existing_transcription = get_transcription_from_database(session, url)

            if existing_transcription:
                send_progress("cache_found", "Using cached transcription", 95)

                # Ensure transcript file exists, create if missing
                transcript_file = ensure_transcript_file_exists(
                    existing_transcription.transcription, url
                )

                return existing_transcription.transcription, existing_transcription.language, transcript_file

            # If not in database, download and transcribe
            send_progress("downloading", "Downloading audio from video", 8)
            model = whisper.load_model("base")
            audio_file = download_audio(url)
            send_progress("downloaded", "Audio downloaded, starting transcription", 15)

            # Transcription with real-time progress (20% to 90%)
            language, transcription = transcribe_audio_with_model(model, audio_file)
            send_progress("transcribed", "Transcription complete", 92)

            # Save transcription to file
            send_progress("saving", "Saving transcription", 95)
            transcription_file = save_transcription(transcription, url)

            # Save to database
            save_transcription_to_database(session, url, language, transcription)
            send_progress("saved", "Saved to database", 98)

            return transcription, language, transcription_file
    except Exception as e:
        raise


def main():
    """Main function to transcribe the audio from the given URL."""
    # Suppress stderr to prevent progress bars and warnings from appearing
    sys.stderr = open(os.devnull, 'w')

    # Get URL from command line argument
    if len(sys.argv) < 2:
        send_result(success=False, error="No URL provided. Usage: python hello.py <youtube_url>")
        sys.exit(1)

    url = sys.argv[1]

    try:
        send_progress("started", "Starting transcription process", 0)

        # Get or create transcription
        transcription, language, filepath = get_or_create_transcription(url)

        # Send final result
        send_progress("completed", "Transcription completed successfully", 100)
        send_result(
            success=True,
            transcription=transcription,
            language=language,
            filepath=filepath
        )

    except Exception as e:
        send_result(success=False, error=str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
