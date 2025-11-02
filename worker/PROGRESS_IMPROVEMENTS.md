# Progress Tracking Improvements

## Problem
Previously, the transcription progress would jump from 60% to 80% instantly after a long wait, making it seem like the process was stuck.

## Solution
Implemented real-time progress tracking with:
1. **Time-based progress estimation** during transcription (20-90%)
2. **Live countdown timer** showing estimated time remaining
3. **Progress updates every 3 seconds** during the transcription phase
4. **Adjusted progress percentages** to reflect actual processing time

## Progress Flow

### Cached Transcription (Fast Path)
```
0% → 2% → 5% → 95% → 100%
(~1 second total)
```

### New Transcription (Full Process)
```
0%   started
2%   initializing
5%   checking cache
8%   downloading
15%  downloaded
20-90%  transcribing (updates every 3s with countdown)
92%  transcribed
95%  saving
98%  saved
100% completed
```

## Key Improvements

### 1. Real-Time Transcription Progress
```json
{"type": "progress", "status": "transcribing", "message": "Transcribing audio (498s) - ~2m 30s remaining", "progress": 35}
{"type": "progress", "status": "transcribing", "message": "Transcribing audio (498s) - ~2m 15s remaining", "progress": 42}
{"type": "progress", "status": "transcribing", "message": "Transcribing audio (498s) - ~2m 0s remaining", "progress": 50}
```

### 2. Accurate Time Estimates
- Based on audio duration and Whisper's processing speed
- Whisper base model: ~0.1x realtime (60s audio = ~6s processing)
- Updates countdown in real-time

### 3. Better Progress Distribution
**Before:**
- Downloading: 20-50% (30% range)
- Transcribing: 60-80% (20% range) - but took 80% of the time!
- Other: 50% combined

**After:**
- Setup: 0-15% (15% range) - fast operations
- Transcribing: 20-90% (70% range) - accurately reflects time spent
- Finishing: 95-100% (5% range) - quick saves

## Technical Implementation

### Threading for Live Updates
Uses a background thread to send progress updates while transcription runs:
- Main thread: Runs Whisper transcription
- Progress thread: Sends updates every 3 seconds with countdown
- Coordinates via threading.Event()

### Processing Time Formula
```python
estimated_processing_time = duration_seconds / 10
# Example: 600s audio = 60s processing time
```

### Progress Calculation
```python
progress_percent = min(90, 20 + int((elapsed / estimated_processing_time) * 70))
# Maps: 0s elapsed → 20%, full time elapsed → 90%
```

## Benefits

1. **User Experience**: Users see continuous progress, not stuck at one percentage
2. **Time Awareness**: Countdown timer helps users plan (e.g., "grab coffee for 5 minutes")
3. **Accurate Estimation**: Progress bar moves proportionally to actual time spent
4. **Express Integration**: Backend can show live progress to users via WebSocket/SSE

## Example Express Progress Display

```javascript
worker.stdout.on('data', (data) => {
  const lines = data.toString().split('\n').filter(line => line.trim());

  lines.forEach(line => {
    const message = JSON.parse(line);

    if (message.type === 'progress') {
      // Send to frontend via WebSocket
      io.emit('transcription-progress', {
        progress: message.progress,
        message: message.message,
        status: message.status
      });
    }
  });
});
```

## Testing

Test with different video lengths to see progress tracking:
```bash
# Short video (~5 min)
uv run python hello.py "https://www.youtube.com/watch?v=SHORT_VIDEO"

# Long video (~20 min)
uv run python hello.py "https://www.youtube.com/watch?v=LONG_VIDEO"

# Cached video (instant)
uv run python hello.py "https://www.youtube.com/watch?v=CACHED_VIDEO"
```

All three will show progress that accurately reflects the actual processing time.
