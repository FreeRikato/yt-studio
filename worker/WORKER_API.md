# YouTube Transcription Worker API

This Python worker script transcribes YouTube videos and communicates via JSON messages on stdout.

## Usage

```bash
python hello.py <youtube_url>
```

## Output Format

The worker outputs JSON messages to stdout that can be parsed line-by-line.

### Progress Messages

Progress updates are sent during the transcription process:

```json
{
  "type": "progress",
  "status": "transcribing",
  "message": "Transcribing audio (498s) - ~2m 30s remaining",
  "progress": 35
}
```

#### Progress Status Values

| Status | Description | Progress % | Notes |
|--------|-------------|-----------|-------|
| `started` | Starting transcription process | 0 | Initial state |
| `initializing` | Initializing database and directories | 2 | Quick setup |
| `checking` | Checking for cached transcription | 5 | Database lookup |
| `cache_found` | Using cached transcription | 95 | Skips download/transcribe |
| `downloading` | Downloading audio from video | 8 | Quick download |
| `downloaded` | Audio downloaded, starting transcription | 15 | Ready to transcribe |
| `transcribing` | Transcribing audio with time estimate | 20-90 | Real-time progress updates every 3s |
| `transcribed` | Transcription complete | 92 | Processing done |
| `saving` | Saving transcription | 95 | File save |
| `saved` | Saved to database | 98 | Database commit |
| `completed` | Transcription completed successfully | 100 | Final state |

**Note on Transcribing Progress**:
- The transcribing step (20-90%) updates every 3 seconds with real-time progress
- Includes estimated time remaining (e.g., "Transcribing audio (498s) - ~2m 30s remaining")
- Progress is based on audio duration and actual processing speed
- For reference: Whisper base model processes at ~0.1x realtime on CPU (60s audio = ~6s processing)

### Final Result Message

The final message contains the transcription result:

```json
{
  "type": "result",
  "success": true,
  "transcription": "Full transcription text...",
  "language": "en",
  "filepath": "transcript/video_id_transcription.txt"
}
```

### Error Message

If an error occurs:

```json
{
  "type": "result",
  "success": false,
  "error": "Error message here"
}
```

## Example Express Integration

```javascript
const { spawn } = require('child_process');
const path = require('path');

function transcribeVideo(youtubeUrl) {
  return new Promise((resolve, reject) => {
    const worker = spawn('python', [
      path.join(__dirname, '../worker/hello.py'),
      youtubeUrl
    ]);

    worker.stdout.on('data', (data) => {
      const lines = data.toString().split('\n').filter(line => line.trim());

      lines.forEach(line => {
        try {
          const message = JSON.parse(line);

          if (message.type === 'progress') {
            console.log(`[${message.progress}%] ${message.message}`);
            // Emit progress to client via WebSocket/SSE
          } else if (message.type === 'result') {
            if (message.success) {
              resolve(message);
            } else {
              reject(new Error(message.error));
            }
          }
        } catch (err) {
          console.error('Failed to parse JSON:', line);
        }
      });
    });

    worker.on('error', (error) => {
      reject(error);
    });

    worker.on('close', (code) => {
      if (code !== 0 && code !== null) {
        reject(new Error(`Worker process exited with code ${code}`));
      }
    });
  });
}

// Usage
transcribeVideo('https://www.youtube.com/watch?v=VIDEO_ID')
  .then(result => {
    console.log('Transcription:', result.transcription);
    console.log('Language:', result.language);
    console.log('File:', result.filepath);
  })
  .catch(err => {
    console.error('Error:', err);
  });
```

## Features

- **Progress Tracking**: Real-time progress updates via JSON messages
- **Caching**: Automatically caches transcriptions in SQLite database
- **File Storage**: Saves transcripts to `transcript/` directory
- **Clean Output**: All stderr suppressed, only JSON on stdout
- **Error Handling**: Structured error messages

## Requirements

- Python 3.x
- Dependencies listed in `pyproject.toml` (whisper, yt-dlp, sqlmodel, etc.)
- Run `uv sync` to install dependencies
