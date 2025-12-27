import asyncio
import os
import threading
import uuid
from pypdf import PdfReader
import docx
import json
import io
import speech_recognition as sr
import video_creator
from flask import (Flask, jsonify, render_template, request,
                   send_from_directory)
from pydub import AudioSegment

app = Flask(__name__)

# --- Global dictionary to track task progress with a lock for thread safety ---
tasks = {}
tasks_lock = threading.Lock()

# --- Voice Mapping ---
VOICE_MAP = {
    "English Male": ("en-US-AndrewMultilingualNeural", "English"),
    "English Female": ("en-US-AvaNeural", "English"),
    "Hindi Male": ("hi-IN-MadhurNeural", "Hindi"),
    "Hindi Female": ("hi-IN-SwaraNeural", "Hindi"),
    "Kid":("en-US-AnaNeural","English")
}



@app.route("/")
def index():
    """Renders the main web page."""
    return render_template("index.html", voices=VOICE_MAP.keys())



@app.route("/generate", methods=["POST"])
def generate():
    """Endpoint to start the video generation process."""
    data = request.json
    prompt = data.get("prompt")
    selected_voice_display = data.get("voice")
    orientation = data.get("orientation", "horizontal")
    captions = data.get("captions", True)
    safe_content = data.get("safe_content", True)

    if not all([prompt, selected_voice_display]):
        return jsonify({"error": "Prompt and voice selection are required."}), 400

    technical_voice, language = VOICE_MAP[selected_voice_display]

    task_id = str(uuid.uuid4())

    # Define the main output directory for this task
    task_output_dir = os.path.join(video_creator.MASTER_OUTPUT_DIR, task_id)
    os.makedirs(task_output_dir, exist_ok=True)

    final_video_path = os.path.join(task_output_dir, "final_video.mp4")
    story_file = os.path.join(task_output_dir, "story.txt")

    with tasks_lock:
        tasks[task_id] = {
            "status": "Queued...",
            "state": "PENDING",
            "video_path": final_video_path,
            "story_path": story_file,
            "output_dir": task_output_dir
        }
    # <-- MODIFIED LINE: Added 'language=language' to the args tuple
    thread = threading.Thread(target=unified_task_runner,
                              args=(task_id, prompt, language,
                                    technical_voice, final_video_path,
                                    story_file, orientation, captions, safe_content,
                                    task_output_dir, True)) # True means it IS a prompt
    thread.start()

    return jsonify({"task_id": task_id})

def unified_task_runner(task_id, input_text, language, technical_voice,
                        final_video_path, story_file, orientation, captions,
                        safe_content, assets_dir, is_prompt=True):
    """
    A single, unified task runner that can handle both a prompt (to generate a story)
    or a pre-written script.
    """
    with app.app_context():

        narration_path = os.path.join(assets_dir, "narration.mp3")
        subtitle_path = os.path.join(assets_dir, "subtitles.srt") if captions else None

        def update_status(message, state="PROCESSING"):
            with tasks_lock:
                tasks[task_id]['status'] = message
                tasks[task_id]['state'] = state

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            # --- (All the code for story, audio, and scene generation remains the same) ---
            story = ""
            if is_prompt:
                update_status("✍️ Generating story from prompt...")
                story = video_creator.generate_story_for_video(input_text, language, allow_copyright=(not safe_content), safe_mode=safe_content)
            else:
                update_status("✍️ Using text from uploaded file...")
                story = input_text
            if not story: raise RuntimeError("Failed to get a story script.")
            with open(story_file, "w", encoding="utf-8") as f: f.write(story)
            update_status("🎤 Generating narration audio...")
            loop.run_until_complete(video_creator.generate_story_audio(story, narration_path, technical_voice))
            total_audio_duration = video_creator.get_audio_duration(narration_path)
            if not total_audio_duration: raise RuntimeError("Could not determine audio duration.")
            update_status("🤫 Transcribing audio for scene timing...")
            whisper_segments = video_creator.transcribe_audio_with_timestamps(narration_path, story, language)
            if not whisper_segments: raise RuntimeError("Audio transcription failed.")
            if captions:
                update_status("📜 Creating subtitle file...")
                video_creator.create_srt_subtitle_file(whisper_segments, total_audio_duration, subtitle_path)
            update_status("🗺️ Defining scenes from story...")
            story_sentences = video_creator.split_text_into_sentences(story)
            scenes = video_creator.create_scenes_from_timestamps(story_sentences, whisper_segments, total_audio_duration)
            if not scenes: raise RuntimeError("Failed to create timed scenes.")
            update_status("🎨 Generating image prompts for scenes...")
            scene_texts = [scene['text'] for scene in scenes]
            image_prompts = video_creator.generate_all_prompts_for_scenes(scene_texts)
            if not image_prompts or len(image_prompts) != len(scenes): raise RuntimeError("Image prompt generation failed or mismatched.")
            
            # # --- MODIFIED: Use local music library ---
            # update_status("🎵 Selecting background music...")
            # update_status("🎵 Selecting background music...")
            # # This line now unpacks two values: the path and the license text
            # bg_music_path, music_license_info = video_creator.select_local_music_from_story(story)
            
            # if not bg_music_path:
            #     print("⚠️ Warning: Could not find background music. Video will have no music.")
            # elif music_license_info:
            #     # If license text was found, save it to a file for the upload process
            #     try:
            #         license_file_path = os.path.join(assets_dir, "music_license.txt")
            #         with open(license_file_path, "w", encoding="utf-8") as f: 
            #             f.write(music_license_info)
            #         print(f"✅ Music license info saved to {license_file_path}")
            #     except Exception as e:
            #         print(f"⚠️ Error saving music license info: {e}")
            
             # --- MODIFIED: Use the simplified local music function ---
            update_status("🎵 Selecting background music...")
            bg_music_path, _ = video_creator.select_local_music() # We don't need the second return value (license)
            
            if not bg_music_path:
                print("⚠️ Warning: Could not find background music. Video will have no music.")
            image_paths = video_creator.generate_all_images_concurrently(image_prompts, assets_dir, update_status)
            if not image_paths or len(image_paths) != len(scenes): raise RuntimeError("Mismatch or failure in concurrent image generation.")
            update_status(f"🎞️ Creating {len(scenes)} video clips one by one...")
            video_clips = []
            final_video_duration = total_audio_duration + 2.0
            for i, scene in enumerate(scenes):
                image_path = image_paths[i]
                update_status(f"🎞️ Creating video clip {i + 1}/{len(scenes)}...")
                duration = scene['duration']
                if i == len(scenes) - 1: duration += 2.0
                out_clip_path = os.path.join(assets_dir, f"clip_{i}.mp4")
                created_clip = video_creator.create_dynamically_timed_clip(image_path, duration, out_clip_path, i + 1, orientation)
                if created_clip: video_clips.append(created_clip)
            final_video_duration = total_audio_duration + 2.0
            # --- (End of unchanged section) ---

            # --- NEW: Define your desired position here ---
            # Options: "top_left", "top_right", "bottom_left", "bottom_right"
            watermark_position = "bottom_right"
            
            watermark_file_path = "watermark.png"
            if not os.path.exists(watermark_file_path):
                print(f"⚠️ Watermark file not found at '{watermark_file_path}'. Proceeding without watermark.")
                watermark_file_path = None

            update_status("🎬 Assembling final video...")
            # --- MODIFIED: Pass the new position variable to the function call ---
            video_creator.build_final_video(
                video_clips, narration_path,
                subtitle_path, final_video_duration,
                final_video_path, bg_music_path, assets_dir, language,
                watermark_path=watermark_file_path,
                watermark_position=watermark_position
            )

            with tasks_lock:
                tasks[task_id]['video_url'] = f"/video/{task_id}"

            update_status("✅ Generation Complete! Ready for metadata.", state="SUCCESS")

        except Exception as e:
            error_message = f"❌ Error during video generation: {e}"
            print(error_message)
            update_status(error_message, state="FAILURE")
        finally:
            loop.close()

@app.route("/generate_metadata", methods=["POST"])
def generate_metadata():
    """Endpoint to generate title and description for a completed video."""
    data = request.json
    task_id = data.get("task_id")
    if not task_id:
        return jsonify({"error": "task_id is required."}), 400

    with tasks_lock:
        task = tasks.get(task_id)

    if not task or not task.get("story_path"):
        return jsonify({"error": "Task or story file not found."}), 404

    story_path = task.get("story_path")
    if not os.path.exists(story_path):
        return jsonify({"error": "Story file is missing."}), 404

    try:
        with open(story_path, "r", encoding="utf-8") as f:
            story = f.read()
        title, description = video_creator.generate_title_and_description(story)
        return jsonify({"title": title, "description": description})
    except Exception as e:
        return jsonify({"error": f"Failed to generate metadata: {e}"}), 500

def extract_text_from_file(file_storage):
    """Extracts text from an uploaded file (PDF or DOCX)."""
    filename = file_storage.filename.lower()
    text = ""
    try:
        if filename.endswith('.pdf'):
            # Use an in-memory stream to read the file
            pdf_stream = io.BytesIO(file_storage.read())
            reader = PdfReader(pdf_stream)
            for page in reader.pages:
                text += page.extract_text() + "\n"
        elif filename.endswith('.docx'):
            # docx library can read from a file-like object
            doc = docx.Document(file_storage.stream)
            for para in doc.paragraphs:
                text += para.text + "\n"
        return text.strip()
    except Exception as e:
        print(f"Error extracting text from {filename}: {e}")
        return None


@app.route("/generate_from_upload", methods=["POST"])
def generate_from_upload():
    """Endpoint to start video generation from an uploaded file."""
    if 'file' not in request.files:
        return jsonify({"error": "No file part in the request."}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No selected file."}), 400

    # --- Extract data from the form ---
    selected_voice_display = request.form.get("voice")
    orientation = request.form.get("orientation", "horizontal")
    captions = request.form.get("captions", "true").lower() == "true"
    # NOTE: For PDF content, it's better to bypass Gemini's story generation
    # and its safety filters, as we are providing the exact text.
    safe_content = False 

    # --- Validate input ---
    if not all([file, selected_voice_display]):
        return jsonify({"error": "File and voice selection are required."}), 400

    # --- Extract text from the uploaded file ---
    story_text = extract_text_from_file(file)
    if not story_text:
        return jsonify({"error": "Could not extract text from the uploaded file or file type is not supported (PDF/DOCX)."}), 400

    technical_voice, language = VOICE_MAP[selected_voice_display]

    task_id = str(uuid.uuid4())
    task_output_dir = os.path.join(video_creator.MASTER_OUTPUT_DIR, task_id)
    os.makedirs(task_output_dir, exist_ok=True)

    final_video_path = os.path.join(task_output_dir, "final_video.mp4")
    story_file = os.path.join(task_output_dir, "story.txt")

    with tasks_lock:
        tasks[task_id] = {
            "status": "Queued...",
            "state": "PENDING",
            "video_path": final_video_path,
            "story_path": story_file,
            "output_dir": task_output_dir
        }

    # IMPORTANT: We pass the extracted 'story_text' directly to the task runner
    thread = threading.Thread(target=unified_task_runner,
                              args=(task_id, story_text, language,
                                    technical_voice, final_video_path,
                                    story_file, orientation, captions, False, # safe_content is false for scripts
                                    task_output_dir, False)) # False means it is NOT a prompt
    thread.start()


    return jsonify({"task_id": task_id})


@app.route("/publish", methods=["POST"])
def publish():
    """Endpoint to start the video publishing process, with optional scheduling."""
    data = request.json
    generation_task_id = data.get("task_id")
    title = data.get("title", "AI-Generated Video")
    description = data.get("description", "This video was created by an AI.")
    publish_at = data.get("publish_at")  # Get schedule time from request

    if not generation_task_id: return jsonify({"error": "task_id is required."}), 400

    with tasks_lock:
        generation_task = tasks.get(generation_task_id)

    if not generation_task or generation_task.get("state") != "SUCCESS":
        return jsonify({"error": "Generation task not found or not complete."}), 404

    final_video_path = generation_task.get("video_path")
    if not os.path.exists(final_video_path):
        return jsonify({"error": f"Video file not found."}), 404

    publish_task_id = str(uuid.uuid4())
    with tasks_lock:
        tasks[publish_task_id] = {
            "status": "Queued for publishing...", "state": "PENDING"
        }

    def publish_runner(p_task_id, video_path, video_title, video_desc, schedule_time):
        """Worker thread for publishing, now with scheduling."""
        with app.app_context():
            def update_status(message, state="PROCESSING"):
                with tasks_lock:
                    tasks[p_task_id]['status'] = message
                    tasks[p_task_id]['state'] = state
            try:
                update_status("🔐 Authenticating...")
                youtube = video_creator.get_authenticated_service()
                update_status("⏫ Uploading to YouTube...")
                
                # --- FIX STARTS HERE ---
                # 1. Capture the returned video ID from the upload function
                video_id = video_creator.upload_video(
                    youtube, video_path, title=video_title,
                    description=video_desc, tags=["AI", "Python", "GenerativeAI"],
                    publish_at=schedule_time
                )
                
                # 2. Add the video_id to the task dictionary for the frontend
                msg = "✅ Complete! Video scheduled." if schedule_time else "✅ Complete! Video uploaded."
                with tasks_lock:
                    tasks[p_task_id]['status'] = msg
                    tasks[p_task_id]['state'] = "SUCCESS"
                    tasks[p_task_id]['video_id'] = video_id # <-- THIS IS THE CRUCIAL ADDITION
                # --- FIX ENDS HERE ---

            except Exception as e:
                update_status(f"❌ Error during publishing: {e}", state="FAILURE")

    thread = threading.Thread(target=publish_runner,
                              args=(publish_task_id, final_video_path,
                                    title, description, publish_at))
    thread.start()
    return jsonify({"task_id": publish_task_id})
# Add these imports at the top of Webapp.py


# ... (keep all your existing code)

@app.route("/extract_text_from_pdf", methods=["POST"])
def extract_text_from_pdf():
    """Endpoint to handle PDF upload and extract text."""
    if 'pdf_file' not in request.files:
        return jsonify({"error": "No PDF file found."}), 400

    file = request.files['pdf_file']
    if file.filename == '':
        return jsonify({"error": "No selected file."}), 400

    if file and file.filename.lower().endswith('.pdf'):
        try:
            # Read the file in memory
            pdf_stream = io.BytesIO(file.read())
            reader = PdfReader(pdf_stream)
            
            # Extract text from all pages
            extracted_text = ""
            for page in reader.pages:
                extracted_text += page.extract_text() + "\n" # Add a newline between pages

            return jsonify({"text": extracted_text.strip()})

        except Exception as e:
            print(f"ERROR: PDF processing failed. Details: {e}")
            return jsonify({"error": "Failed to process the PDF file."}), 500

    return jsonify({"error": "Invalid file type. Please upload a PDF."}), 400

# ADD THIS NEW ENDPOINT to Webapp.py

@app.route('/delete_token', methods=['POST'])
def delete_token():
    """Deletes the authentication token and the saved user info."""
    try:
        token_path = video_creator.TOKEN_PICKLE_FILE
        user_info_path = 'user_info.json'
        
        if os.path.exists(token_path):
            os.remove(token_path)
        
        if os.path.exists(user_info_path):
            os.remove(user_info_path)

        print("✅ Authentication token and user info deleted successfully.")
        return jsonify({"message": "Account unlinked. Please publish a video to log in again."})

    except Exception as e:
        print(f"❌ Error deleting token files: {e}")
        return jsonify({"error": "An error occurred while unlinking the account."}), 500

@app.route("/task_status/<task_id>")
def task_status(task_id):
    """Endpoint for the frontend to check task status."""
    with tasks_lock:
        task = tasks.get(task_id)
    if task is None:
        return jsonify({"status": "Task not found.", "state": "NOT_FOUND"}), 404
    return jsonify(task)


@app.route("/transcribe_audio", methods=["POST"])
def transcribe_audio():
    """Endpoint to handle audio upload and transcription."""
    if 'audio_data' not in request.files:
        return jsonify({"error": "No audio file found."}), 400
    audio_file = request.files['audio_data']
    temp_id = uuid.uuid4()
    temp_path = f"temp_audio_{temp_id}.webm"
    wav_path = f"temp_audio_{temp_id}.wav"
    audio_file.save(temp_path)
    try:
        AudioSegment.from_file(temp_path).export(wav_path, format="wav")
    except Exception as e:
        print(f"ERROR: Audio conversion failed. Details: {e}")
        video_creator.cleanup(temp_path)
        return jsonify({"error": "Audio processing failed. FFmpeg might be missing."}), 500
    recognizer = sr.Recognizer()
    try:
        with sr.AudioFile(wav_path) as source:
            audio_data = recognizer.record(source)
            selected_voice_display = request.form.get("voice")
            _, language = VOICE_MAP[selected_voice_display]
            lang_code = "hi-IN" if language == "Hindi" else "en-US"
            text = recognizer.recognize_google(audio_data, language=lang_code)
            return jsonify({"text": text})
    except sr.UnknownValueError:
        return jsonify({"error": "Could not understand audio."}), 400
    except sr.RequestError as e:
        return jsonify({"error": f"Speech recognition service error: {e}"}), 500
    finally:
        video_creator.cleanup(temp_path, wav_path)


@app.route('/video/<task_id>')
def serve_video(task_id):
    """Serves the generated video file for preview."""
    with tasks_lock:
        task = tasks.get(task_id)

    if not task or not task.get('output_dir'):
        return "Video task not found.", 404

    try:
        # Serve final_video.mp4 from the task's specific output directory
        return send_from_directory(task['output_dir'], "final_video.mp4", as_attachment=False)
    except FileNotFoundError:
        return "Video file not found on server.", 404

@app.route('/get_user_info')
def get_user_info():
    """Provides user info from the saved JSON file to the frontend."""
    user_info_file = 'user_info.json'
    if os.path.exists(user_info_file):
        with open(user_info_file, 'r') as f:
            return jsonify(json.load(f))
    # Return a default object if the user is not logged in
    return jsonify({'name': '', 'picture': ''}), 404

# ADD THIS NEW ENDPOINT to Webapp.py

@app.route('/trigger_auth', methods=['POST'])
def trigger_auth():
    """
    Endpoint to solely initiate the Google authentication process.
    It doesn't upload a file; it just gets the user credentials.
    """
    try:
        # This function handles the entire auth flow and saves user_info.json
        video_creator.get_authenticated_service()
        return jsonify({"message": "Authentication successful."})
    except Exception as e:
        # This can happen if the user closes the authentication pop-up window
        print(f"Authentication was cancelled or failed: {e}")
        return jsonify({"error": "Authentication was not completed."}), 400


if __name__ == "__main__":
    app.run(debug=True) 