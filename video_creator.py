import os
import re
import json
import shutil
import pickle
import random
import asyncio
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed # <-- ADD THIS LINE
import time
import requests
import whisper
import edge_tts
import google.generativeai as genai
import google.auth.transport.requests
import google_auth_oauthlib.flow
import googleapiclient.discovery
import googleapiclient.http
from google.api_core import exceptions as google_exceptions


# --- CONFIGURATION ---
GEMINI_API_KEYS = [
2 or more keys
     
]
CURRENT_KEY_INDEX = 0
# MUSIC_LIBRARY_DIR = "music"
# MUSIC_MOODS = ["Calm", "Dramatic", "Modern", "Mystery", "Nature", "Romantic", "Sentimental", "Upbeat"]
#JAMENDO_API_KEY =  # Public key, but you can register for your own
MASTER_OUTPUT_DIR = "GENERATED_VIDEOS"
# --- YOUTUBE API FILES ---
CLIENT_SECRETS_FILE = "client_secrets.json"
TOKEN_PICKLE_FILE = "token.pickle"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/userinfo.profile"
]

# --- FONT FOR SUBTITLES ---
# IMPORTANT: Ensure this font file is in the same directory as your scripts
# --- FONT FOR SUBTITLES --- # <-- MODIFIED SECTION
# IMPORTANT: Ensure both font files are in the same directory as your scripts
ENGLISH_FONT_NAME = "Luckiest Guy"
ENGLISH_FONT_PATH = "LuckiestGuy-Regular.ttf"
HINDI_FONT_NAME = "Noto Sans Devanagari"
HINDI_FONT_PATH = "NotoSansDevanagari-Regular.ttf"

# --- API SETUP ---
def configure_genai():
    """Initializes or re-initializes Gemini with the CURRENT key."""
    global CURRENT_KEY_INDEX, gemini_model

    key = GEMINI_API_KEYS[CURRENT_KEY_INDEX]
    genai.configure(api_key=key)

    # 🔥 MUST recreate the model after reconfiguring
    gemini_model = genai.GenerativeModel("gemini-2.5-flash")

    print(f"🔑 Gemini configured with Key Index: {CURRENT_KEY_INDEX}")

#Initialize key rotation variables    
configure_genai()
gemini_model = genai.GenerativeModel("gemini-2.5-flash")

# --- STORY, PROMPT & METADATA GENERATION ---
# --- NEW FUNCTION 1: DEDICATED KEY SWITCHER ---
def rotate_api_key():
    """
    Switches to the next available API key in the list.
    Returns True if switched, False if only one key exists.
    """
    global CURRENT_KEY_INDEX
    if len(GEMINI_API_KEYS) <= 1:
        print("⚠️ Only one API key provided. Cannot switch.")
        return False
    
    print(f"⚠️ 429 Quota Error on Key #{CURRENT_KEY_INDEX}. Switching...")
    CURRENT_KEY_INDEX = (CURRENT_KEY_INDEX + 1) % len(GEMINI_API_KEYS)
    configure_genai()
    return True

# --- NEW FUNCTION 2: REQUEST HANDLER (HANDLES ONLY 429 ERRORS) ---
def generate_with_key_rotation(prompt):
    """
    Makes a request to Gemini. 
    If a 429/Quota error occurs, it rotates keys and retries.
    It stops if all keys are exhausted.
    """
    # Try exactly as many times as we have keys (plus one extra retry just in case)
    max_retries = len(GEMINI_API_KEYS) + 1
    attempt = 0

    while attempt < max_retries:
        try:
            # Make the actual API call
            response = gemini_model.generate_content(prompt)
            return response
            
        except google_exceptions.ResourceExhausted:
            print(f"⚠️ 429 Quota Error on Key Index {CURRENT_KEY_INDEX}.")
            
            # Switch Key
            switched = rotate_api_key()
            
            # IMPORTANT: Increment attempt so we don't loop forever
            attempt += 1 
            
            if not switched:
                print("❌ Quota exceeded and no other keys available.")
                return None
            
            print(f"🔄 Retrying with new key (Attempt {attempt}/{max_retries})...")
            time.sleep(2) # Wait 2 seconds before hitting the next key
            continue # Retry the loop with the new key

        except Exception as e:
            # Catch generic errors that might contain "429" or "Quota"
            error_str = str(e).lower()
            if "429" in error_str or "quota" in error_str:
                print(f"⚠️ Quota Error (Generic) on Key Index {CURRENT_KEY_INDEX}.")
                rotate_api_key()
                attempt += 1 # Increment here too!
                time.sleep(2)
                continue
            
            print(f"❌ Error during generation: {e}")
            # If it's a non-quota error (like a bad prompt), stop immediately
            return None
            
    print("❌ All API keys are currently exhausted.")
    return None

# --- UPDATED FUNCTION 3: CONTENT SAFETY HANDLER ---
# --- UPDATED FUNCTION 3: CONTENT SAFETY HANDLER ---
def safe_gemini_text(prompt, max_retries=2, soften_label="clean, family-friendly, factual"):
    """
    Handles CONTENT SAFETY blocks.
    Uses 'generate_with_key_rotation' to handle the networking/keys.
    """
    # 1. Try the original prompt
    response = generate_with_key_rotation(prompt)
    
    # If we got a None response, it means Quota is dead or a hard error occurred.
    # We should NOT try to soften, just return None.
    if response is None:
        return None

    if response.candidates and response.candidates[0].content.parts:
        return response.candidates[0].content.parts[0].text.strip()
    
    # Only reach here if response exists but has no text (Safety Block)
    print(f"⚠️ Content blocked by safety filters. Attempting to soften prompt...")

    # 2. If blocked by SAFETY, try to soften/rewrite the prompt
    for attempt in range(max_retries):
        soft_prompt = f"Rewrite this as a {soften_label} narration. Keep the main characters, names, and facts intact. Do NOT generalize or remove proper nouns. Original request: {prompt}"
        
        response = generate_with_key_rotation(soft_prompt)

        # Again, check if quota died during retry
        if response is None: 
            return None

        if response.candidates and response.candidates[0].content.parts:
            return response.candidates[0].content.parts[0].text.strip()
        
        print(f"⚠️ Softened prompt failed (attempt {attempt+1}).")

    print(f"🚫 Giving up on text generation.")
    return None

# --- UPDATED MAIN FUNCTION ---
def generate_story_for_video(topic, language="English", allow_copyright=True, safe_mode=True):
    """Generates a Mahabharata-themed narration script."""
    print(f"✍️  Generating Mahabharata story for topic: {topic}...")

    copyright_instruction = "" if allow_copyright else "Avoid copyrighted characters (generalize if needed)."

    if language.lower() == 'hindi':
        prompt = (
            f"महाकाव्य महाभारत की घटना '{topic}' पर आधारित एक छोटी, अत्यंत प्रभावशाली और नाटकीय कथा लिखें। "
            f"कहानी लगभग 80-100 शब्दों की होनी चाहिए। "
            f"भाषा: शुद्ध हिंदी, ओजस्वी और महाकाव्य (Epic) शैली में। देवनागरी लिपि का प्रयोग करें। "
            f"{copyright_instruction} "
            f"**केवल कथन (Narration) पाठ लिखें। कोई दृश्य निर्देश या कोष्ठक न जोड़ें।**"
        )
    else:
        prompt = (
            f"Write a short, engaging narrative from the epic Mahabharata focusing on: '{topic}'. "
            f"The story should be around 80-100 words. "
            f"Tone: Epic, dramatic, ancient, and divine. "
            f"{copyright_instruction} Avoid explicit gore. "
            f"**Only provide the narration text. Do NOT include sound effects, scene directions, or parentheses.**"
        )

    # --- LOGIC SPLIT BASED ON USER PREFERENCE ---
    
    if safe_mode:
        # If Safe Mode is ON: Use the function that rewrites prompts on failure
        story_text = safe_gemini_text(prompt)
    else:
        # If Safe Mode is OFF: Use the rotation handler directly (No rewriting)
        print("⚠️ Safe Mode is OFF. Using raw prompt with key rotation...")
        response = generate_with_key_rotation(prompt)
        story_text = response.text.strip() if response and response.text else None

    if not story_text:
        raise RuntimeError("Error generating story: No text returned from Gemini.")

    # Clean the text
    clean_text = re.sub(r'\(.*?\)', '', story_text)
    clean_text = re.sub(r'Narrator:', '', clean_text, flags=re.IGNORECASE)
    clean_text = clean_text.replace('\n\n', ' ').replace('\n', ' ').strip().replace('*', '')

    return clean_text

def generate_all_prompts_for_scenes(scene_texts):
    """Generates a list of detailed Mahabharata image prompts for all scenes."""
    print(f"🎨 Generating {len(scene_texts)} Mahabharata image prompts...")
    formatted_scenes = "\n".join([f"{i+1}. \"{text}\"" for i, text in enumerate(scene_texts)])
    
    prompt = f"""
    Based on the following numbered list of story sentences from the Mahabharata, create one detailed, standalone image prompt for each sentence.

    **Story Sentences:**
    {formatted_scenes}

    **Instructions for Each Prompt:**
    1. For each sentence number, write one corresponding image prompt.
    2. **Style:** Cinematic, Hyper-Realistic, Ancient Indian Vedic Art, 8k resolution, Golden Hour lighting, Divine Atmosphere.
    3. **Theme:** MAHABHARATA EPIC. Use keywords like: "Golden Armor", "Vedic Chariots", "Kurukshetra Battlefield", "Ancient Indian Palaces", "Saffron Flags", "Divine Arrows", "Peacock Feathers".
    4. **Details:** Describe characters (like Krishna, Arjuna, Karna, Bhishma, Draupadi) with traditional Indian attire, gold crowns (Mukut), and heavy jewelry.
    5. **Negative Prompts:** Add ",--no text, words, letters, modern clothing, cars, guns, western architecture, sunglasses" to the end of every prompt.
    6. **Format:** Start each prompt with "Prompt [number]:". Do not add any other text.
    """

    response_text = safe_gemini_text(prompt)
    if not response_text:
        raise RuntimeError("No response returned from Gemini for image prompts.")
    
    prompts = re.findall(r'Prompt \d+:\s*(.*)', response_text)
    if not prompts or len(prompts) != len(scene_texts):
        print("⚠️ Warning: Prompt generation returned an unexpected format. Falling back to line-by-line parsing.")
        prompts = [
            line.strip().replace(f"Prompt {i+1}:", "").strip()
            for i, line in enumerate(response_text.strip().split('\n')) if line.strip()
        ]
    print(f"✅ Successfully generated {len(prompts)} prompts.")
    return prompts

def generate_title_and_description(story):
    """Generates a YouTube title and description tailored for Mahabharata content."""
    print("🤖 Generating title and description...")
    try:
        prompt = (
            f'Based on the following Mahabharata story, create a viral, catchy YouTube Short title (max 60 chars) '
            f'and a brief description with relevant hashtags. Return valid JSON with keys: "title" and "description".\n\nStory: """{story}"""')
        response = gemini_model.generate_content(prompt)
        
        json_response_text = response.text.strip().replace("```json", "").replace("```", "").strip()
        metadata = json.loads(json_response_text)

        title = metadata.get("title", "Mahabharata Epic Story")
        description = metadata.get("description", "A tale from the ancient epic Mahabharata. #Mahabharata #Krishna #Arjuna #Hinduism #History #Epic")
        
        return title, description

    except Exception as e:
        print(f"⚠️  Error generating metadata: {e}")
        return "Mahabharata Epic", "An amazing story from the Mahabharata. #Mahabharata"


# def generate_music_keyword(story_text):
#     """
#     Generates a single background music keyword from a predefined list of moods.
#     """
#     print("💡 Analyzing story mood for a music keyword...")

#     # Convert the list of moods into a string for the prompt
#     mood_list_str = ", ".join(MUSIC_MOODS)

#     prompt = f"""
#     Analyze the mood and theme of the following story.
#     Story: "{story_text}"

#     From the following list of moods, choose the single best one that describes the story:
#     **{mood_list_str}**

#     **IMPORTANT: Respond with ONLY the chosen mood from the list. Do not add any other text, explanations, or punctuation.**
#     """
#     keyword = safe_gemini_text(prompt)

#     if keyword:
#         # Clean the keyword and check if it's a valid choice from your list
#         clean_keyword = keyword.strip().title() # Capitalize to match list format
#         if clean_keyword in MUSIC_MOODS:
#             print(f"✅ Suggested Music Keyword: '{clean_keyword}'")
#             return clean_keyword.lower() # Return lowercase for folder matching
#         else:
#             print(f"⚠️ Gemini returned an invalid mood ('{keyword}'). Choosing a random default.")
#             return random.choice(MUSIC_MOODS).lower()
#     else:
#         print("❌ Error generating music keyword. Using a random default.")
#         return random.choice(MUSIC_MOODS).lower()

# --- AUDIO & SUBTITLE FUNCTIONS ---

async def generate_story_audio(story_text, output_path, voice_name="en-US-AvaNeural"):
    """Generates and saves the narration audio for the story."""
    print("🎤 Generating narration audio...")
    try:
        communicate = edge_tts.Communicate(text=story_text, voice=voice_name)
        await communicate.save(output_path)
        print(f"✅ Narration saved as: {output_path}")
        return output_path
    except Exception as e:
        raise RuntimeError(f"Error generating audio: {e}")

def get_audio_duration(audio_path):
    """Gets the precise duration of an audio file using ffprobe."""
    command = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", audio_path]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        return float(result.stdout)
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        print("❌ ffprobe not found or failed. Please ensure FFmpeg is installed and in your system's PATH.")
        return None
whisper_model = whisper.load_model("tiny")
def transcribe_audio_with_timestamps(audio_path, story_text, language="English"):
    """Uses Whisper to get word-level timestamps for accurate scene timing."""
    print(f"🤫 Transcribing audio for scene timing in {language}...")
    # Map friendly language name to Whisper's language code
    language_code = 'hi' if language.lower() == 'hindi' else 'en'
    try:
        
        result = whisper_model.transcribe(
            audio_path, word_timestamps=True, language=language_code, initial_prompt=story_text) # <-- LANGUAGE IS NOW DYNAMIC
        print("✅ Transcription complete.")
        return result['segments']
    except Exception as e:
        raise RuntimeError(f"Error during audio transcription: {e}")
    
def format_srt_time(seconds):
    """Converts seconds to the SRT time format HH:MM:SS,ms"""
    hours, remainder = divmod(seconds, 3600)
    minutes, remainder = divmod(remainder, 60)
    secs, millis = divmod(remainder, 1)
    return f"{int(hours):02}:{int(minutes):02}:{int(secs):02},{int(millis*1000):03}"

def create_srt_subtitle_file(segments, total_audio_duration, output_path):
    """Creates a standard .srt subtitle file with 3-5 words per line."""
    print("📜 Creating .srt subtitle file...")
    WORDS_PER_SUBTITLE = 2
    all_words = [word for seg in segments for word in seg.get('words', [])]
    if not all_words:
        print("❌ No words with timestamps found to create subtitles.")
        return

    with open(output_path, "w", encoding="utf-8") as f:
        subtitle_index = 1
        for i in range(0, len(all_words), WORDS_PER_SUBTITLE):
            chunk = all_words[i : i + WORDS_PER_SUBTITLE]
            if not chunk: continue
            start_time = chunk[0]['start']
            end_time = chunk[-1]['end']
            text = " ".join([word['word'].strip() for word in chunk])
            if i + WORDS_PER_SUBTITLE >= len(all_words):
                end_time = total_audio_duration
            f.write(f"{subtitle_index}\n")
            f.write(f"{format_srt_time(start_time)} --> {format_srt_time(end_time)}\n")
            f.write(f"{text}\n\n")
            subtitle_index += 1
    print(f"✅ Subtitle file saved as: {output_path}")

def split_text_into_sentences(text):
    """Splits text into a list of sentences using regex."""
    text = text.replace('\n', ' ').strip()
    # Added Hindi purn viram (।) to the sentence split characters
    sentences = re.split(r'(?<=[.!?।])\s+', text)
    return [s.strip() for s in sentences if s.strip()]

def create_scenes_from_timestamps(sentences, whisper_segments, total_audio_duration):
    """Maps sentences to word-level timestamps to get precise scene durations."""
    all_words = [word for seg in whisper_segments for word in seg.get('words', [])]
    if not all_words: return None
    scenes, word_idx = [], 0
    for i, sentence in enumerate(sentences):
        sentence_word_count = len(sentence.split())
        if word_idx + sentence_word_count <= len(all_words):
            word_chunk = all_words[word_idx : word_idx + sentence_word_count]
            start_time = word_chunk[0]['start']
            end_time = word_chunk[-1]['end']
            if i == len(sentences) - 1:
                end_time = total_audio_duration
            duration = end_time - start_time
            if duration > 0.1:
                scenes.append({"text": sentence, "duration": duration})
            word_idx += sentence_word_count
        else:
            print(f"⚠️ Word count mismatch. Could not process sentence: '{sentence}'")
            break
    return scenes


# --- MUSIC & IMAGE ASSET FUNCTIONS ---

# def get_top_track(keyword, output_dir):
#     """Searches Jamendo for the most downloaded track by keyword."""
#     print(f"🎵 Searching Jamendo for top track with keyword: '{keyword}'...")
#     url = "https://api.jamendo.com/v3.0/tracks"
#     params = {
#         "client_id": JAMENDO_API_KEY, "format": "json", "limit": 1,
#         "order": "downloads_total", "search": keyword, "audioformat": "mp31",
#         "include": "musicinfo", "license_cc": "by-sa,by,by-nc,by-nc-sa,cc-zero"
#     }
#     try:
#         response = requests.get(url, params=params, timeout=20)
#         response.raise_for_status()
#         data = response.json()
#         return data["results"][0] if data.get("results") else None
#     except requests.exceptions.RequestException as e:
#         print(f"❌ Error querying Jamendo API: {e}")
#         return None

# def download_mp3(url, filename, output_dir):
#     """Downloads an MP3 from a URL."""
#     safe_filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
#     file_path = Path(output_dir) / safe_filename
#     if file_path.exists():
#         print(f"✅ Background music already exists: {file_path}")
#         return str(file_path)
#     print(f"⬇️  Downloading music: {filename}")
#     try:
#         with requests.get(url, stream=True, timeout=60) as r:
#             r.raise_for_status()
#             with open(file_path, "wb") as f:
#                 for chunk in r.iter_content(chunk_size=8192):
#                     f.write(chunk)
#         print(f"✅ Music downloaded: {file_path}")
#         return str(file_path)
#     except requests.exceptions.RequestException as e:
#         print(f"❌ Error downloading music: {e}")
#         return None

# def select_local_music_from_story(story_text):
#     """
#     Selects a random local music file and its corresponding license text from a nested folder structure.
#     """
#     print("🎵 Selecting local background music...")
#     mood_keyword = generate_music_keyword(story_text)
#     try:
#         available_moods = [d for d in os.listdir(MUSIC_LIBRARY_DIR) if os.path.isdir(os.path.join(MUSIC_LIBRARY_DIR, d))]
#         if not available_moods:
#             print(f"❌ No mood folders found in '{MUSIC_LIBRARY_DIR}'.")
#             return None, None
#     except FileNotFoundError:
#         print(f"❌ Music library directory not found: '{MUSIC_LIBRARY_DIR}'")
#         return None, None

#     target_mood = None
#     for mood in available_moods:
#         if mood.lower() in mood_keyword.lower():
#             target_mood = mood
#             break

#     if not target_mood:
#         print(f"⚠️ No direct mood match for '{mood_keyword}'. Using a default mood.")
#         target_mood = "Calm" if "Calm" in available_moods else random.choice(available_moods)

#     mood_path = os.path.join(MUSIC_LIBRARY_DIR, target_mood)
#     try:
#         # --- NEW: Select a random numbered subfolder ---
#         subfolders = [d for d in os.listdir(mood_path) if os.path.isdir(os.path.join(mood_path, d))]
#         if not subfolders:
#             print(f"❌ No numbered subfolders found in '{mood_path}'.")
#             return None, None
        
#         selected_subfolder = random.choice(subfolders)
#         song_pack_path = os.path.join(mood_path, selected_subfolder)
#         print(f"✅ Selected song pack: '{song_pack_path}'")

#         # --- MODIFIED: Use song_pack_path to find files ---
#         music_files = [f for f in os.listdir(song_pack_path) if f.lower().endswith(('.mp3', '.wav', '.ogg', '.flac'))]
#         if not music_files:
#             print(f"❌ No music files found in '{song_pack_path}'.")
#             return None, None
        
#         selected_file = random.choice(music_files)
#         music_path = os.path.join(song_pack_path, selected_file)
        
#         # --- MODIFIED: Use song_pack_path to find license ---
#         license_text = None
#         # Scan inside the numbered subfolder for the license file
#         for item in os.listdir(song_pack_path):
#             if item.lower().endswith(('.txt', '.md', '.license')):
#                 potential_license_path = os.path.join(song_pack_path, item)
#                 try:
#                     with open(potential_license_path, "r", encoding="utf-8") as f:
#                         license_text = f.read()
#                     print(f"✅ Found and read license file: '{potential_license_path}'")
#                     break  # Use the first one found
#                 except Exception as e:
#                     print(f"⚠️  Could not read license file {potential_license_path}: {e}")
        
#         if not license_text:
#             print("ℹ️  No license file found in the directory.")
            
#         print(f"✅ Selected music: '{music_path}'")
#         return music_path, license_text
        
#     except FileNotFoundError:
#         print(f"❌ Mood or subfolder directory not found: '{mood_path}'")
#         return None, None

def select_local_music():
    """
    Selects the predefined 'MUSIC.mp3' file from the same directory.
    """
    print("🎵 Selecting local background music...")
    music_file = 'music.mp3'
    
    if os.path.exists(music_file):
        print(f"✅ Found music file: '{music_file}'")
        # Return the path and None for license info, as it's a single file
        return music_file, None
    else:
        print(f"❌ Music file '{music_file}' not found. The video will proceed without music.")
        return None, None

GLOBAL_SEED = 4141
# Add a global seed variable at the top of your script
def generate_image_from_pollinations(prompt_text, index, output_dir):
    """Generates an image using Pollinations.ai API with a consistent seed."""
    print(f"🖼️ Generating image {index + 1}...")
    
    # Add seed to parameters
    full_prompt = f"{prompt_text}, vertical aspect ratio"
    encoded_prompt = requests.utils.quote(full_prompt)
    
    # Append the seed and model to the URL for better quality
    image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?seed={GLOBAL_SEED}&width=1080&height=1920&model=flux"
    
    try:
        response = requests.get(image_url, timeout=180)
        response.raise_for_status()
        filepath = os.path.join(output_dir, f"image_{index + 1}.jpg")
        with open(filepath, "wb") as f:
            f.write(response.content)
        print(f"✅ Image saved: {filepath}")
        return filepath
    except requests.exceptions.RequestException as e:
        print(f"❌ Error downloading image {index + 1}: {e}")
        return None

# --- VIDEO ASSEMBLY FUNCTIONS ---
def generate_all_images_concurrently(prompts, output_dir, update_status_func=None):
    """
    MODIFIED: Generates images SEQUENTIALLY (One by One) to avoid 524 Errors.
    We keep the function name the same so you don't have to change your main code.
    """
    if update_status_func:
        update_status_func(f"🖼️ Generating {len(prompts)} images sequentially...")

    image_paths = []

    # Simple Loop: Finish one, then start the next
    for i, prompt in enumerate(prompts):
        
        # Call the worker function directly
        path = generate_image_from_pollinations(prompt, i, output_dir)
        
        if path:
            image_paths.append(path)
        else:
            print(f"⚠️ Warning: Image {i+1} failed, but continuing...")
        
        # IMPORTANT: Wait 2 seconds between requests to be polite to the server
        # This prevents the 524 Gateway Timeout error.
        time.sleep(2) 

    # Check if we got images
    if not image_paths:
        raise RuntimeError("All images failed to generate.")

    print("✅ All images generated successfully.")
    return image_paths

def create_all_clips_concurrently(scenes_data, image_paths, orientation, assets_dir, update_status_func=None):
    """
    Creates all video clips concurrently using a process pool.
    """
    if update_status_func:
        update_status_func(f"🎞️ Creating {len(scenes_data)} video clips concurrently...")

    clip_paths = [None] * len(scenes_data)
    # Use a process pool for CPU-bound tasks like video encoding
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as executor:
        future_to_index = {}
        for i, scene in enumerate(scenes_data):
            duration = scene['duration']
            if i == len(scenes_data) - 1: # Add extra time to the last clip
                duration += 2.0
            
            output_clip_path = os.path.join(assets_dir, f"clip_{i}.mp4")
            
            future = executor.submit(
                create_dynamically_timed_clip,
                image_paths[i], duration, output_clip_path, i + 1, orientation
            )
            future_to_index[future] = i

        for future in as_completed(future_to_index):
            index = future_to_index[future]
            try:
                path = future.result()
                if path:
                    clip_paths[index] = path
            except Exception as e:
                print(f"❌ Error processing future for clip {index + 1}: {e}")
    
    if any(p is None for p in clip_paths):
        raise RuntimeError("One or more video clips failed to render.")

    print("✅ All clips created successfully.")
    return clip_paths



def create_dynamically_timed_clip(image_path, duration, output_path, clip_num, orientation):
    """Creates a single, silent video clip with a smooth zoom effect using FFmpeg."""
    if duration <= 0: return None
    
    resolution = "1080:1920" if orientation == "vertical" else "1920:1080"
    fps = 25
    zoom_speed = 0.0030
    
    print(f"🎞️ Creating clip {clip_num} (duration: {duration:.2f}s)...")
    total_frames = int(round(fps * duration))
    zoom_filter = (
        f"scale=10000:-1,zoompan="
        f"z='min(max(zoom,pzoom)+{zoom_speed},2.0)':"
        f"d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={resolution.replace(':', 'x')}"
    )
    command = [
        "ffmpeg", "-y", "-i", image_path, "-vf", zoom_filter,
        "-t", f"{duration:.3f}", "-r", str(fps), "-c:v", "libx264",
        "-pix_fmt", "yuv420p", output_path,
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
        return output_path
    except subprocess.CalledProcessError as e:
        print(f"❌ FFmpeg error on silent clip {clip_num}: {e.stderr}")
        return None

def build_final_video(clips, narration_path, subtitle_path, total_duration, output_name="final_video.mp4", bg_music_path=None, assets_dir="", language="English", watermark_path=None, watermark_position="bottom_right"):
    """Combines clips, narration, subtitles, optional music, and an optional watermark into the final video."""
    if not clips: raise RuntimeError("No clips were generated to build the video.")
    print("\n🎬 Assembling final video...")

    concat_file_path = os.path.join(assets_dir, "concat.txt")
    with open(concat_file_path, "w", encoding='utf-8') as f:
        for clip in clips:
            f.write(f"file '{os.path.abspath(clip).replace(os.sep, '/')}'\n")

    background_video_path = os.path.join(assets_dir, "background_video.mp4")
    concat_command = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_file_path, "-c", "copy", background_video_path]
    try:
        subprocess.run(concat_command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"FFmpeg error during clip concatenation: {e.stderr}")

    inputs = ["-i", background_video_path, "-i", narration_path]
    current_input_index = 2
    
    audio_map_target = "1:a"
    filter_complex_parts = []
    video_map_target = "[v_out]"

    # --- START OF FIX ---
    # Build the video filter chain more robustly
    video_filter_list = []
    if subtitle_path and os.path.exists(subtitle_path):
        if language.lower() == 'hindi':
            font_path, font_name, font_size = HINDI_FONT_PATH, HINDI_FONT_NAME, 20
        else:
            font_path, font_name, font_size = ENGLISH_FONT_PATH, ENGLISH_FONT_NAME, 12
        font_dir_sanitized = os.path.dirname(os.path.abspath(font_path)).replace('\\', '/').replace(':', '\\:')
        subtitle_path_sanitized = subtitle_path.replace('\\', '/').replace(':', '\\:')
        style_options = f"FontName={font_name},FontSize={font_size},PrimaryColour=&HFFFFFF,BorderStyle=0,Bold=1,Alignment=5,Outline=0,Shadow=0,MarginV=220,MarginL=100,MarginR=110"
        video_filter_list.append(f"subtitles='{subtitle_path_sanitized}':fontsdir='{font_dir_sanitized}':force_style='{style_options}'")

    if not video_filter_list:
        # If no filters were added, use the 'null' filter as a placeholder
        video_filter_chain = "[0:v]null"
    else:
        # If filters exist, chain them
        video_filter_chain = f"[0:v]{','.join(video_filter_list)}"
    # --- END OF FIX ---

    if watermark_path and os.path.exists(watermark_path):
        inputs.extend(["-i", watermark_path])
        watermark_input_index = current_input_index
        current_input_index += 1
        
        margin = 10
        if watermark_position == "top_left":
            overlay_filter = f"overlay={margin}:{margin}"
        elif watermark_position == "top_right":
            overlay_filter = f"overlay=W-w-{margin}:{margin}"
        elif watermark_position == "bottom_left":
            overlay_filter = f"overlay={margin}:H-h-{margin}"
        else: 
            overlay_filter = f"overlay=W-w-{margin}:H-h-{margin}"
            
        base_video_chain = f"{video_filter_chain}[base_v]"
        watermark_scale_chain = f"[{watermark_input_index}:v]scale=iw*0.25:-1[watermark_scaled]"
        overlay_chain = f"[base_v][watermark_scaled]{overlay_filter}[v_out]"

        filter_complex_parts.append(base_video_chain)
        filter_complex_parts.append(watermark_scale_chain)
        filter_complex_parts.append(overlay_chain)
    else:
        # If no watermark, the final output of the chain is [v_out]
        final_chain = f"{video_filter_chain}[v_out]"
        filter_complex_parts.append(final_chain)

    if bg_music_path and os.path.exists(bg_music_path):
        inputs.extend(["-i", bg_music_path])
        music_input_index = current_input_index
        current_input_index += 1
        
        fade_start_time = max(0, int(total_duration - 5))
        audio_mix_filter = (
            f"[1:a]volume=1.0[a1];"
            f"[{music_input_index}:a]volume=0.40,afade=t=out:st={fade_start_time}:d=5[a2];"
            f"[a1][a2]amix=inputs=2:duration=longest[a_out]"
        )
        filter_complex_parts.append(audio_mix_filter)
        audio_map_target = "[a_out]"

    maps = ["-map", video_map_target, "-map", audio_map_target]
    final_command = ["ffmpeg", "-y"] + inputs
    final_command.extend(["-filter_complex", ";".join(filter_complex_parts)])
    final_command.extend(maps)
    final_command.extend([
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "192k", "-t", str(total_duration), output_name
    ])

    try:
        subprocess.run(final_command, check=True, capture_output=True, text=True)
        print(f"✅ Final video saved as: {output_name}")
    except subprocess.CalledProcessError as e:
        print(f"❌ FFmpeg error during final assembly: {e.stderr}\n" + " ".join(final_command))
        raise RuntimeError("Final video assembly failed.")


# --- UTILITY & YOUTUBE UPLOAD ---

def cleanup(*paths):
    """Removes temporary files and folders."""
    for path in paths:
        try:
            if os.path.exists(path):
                if os.path.isdir(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
        except OSError as e:
            print(f"Error cleaning up path {path}: {e}")
    print(f"🧹 Cleaned up: {paths}")

def get_authenticated_service():
    """Authenticates with the YouTube API and fetches user profile info."""
    credentials = None
    if os.path.exists(TOKEN_PICKLE_FILE):
        with open(TOKEN_PICKLE_FILE, "rb") as token:
            credentials = pickle.load(token)
    
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(google.auth.transport.requests.Request())
        else:
            flow = google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file(
                CLIENT_SECRETS_FILE, SCOPES)
            credentials = flow.run_local_server(port=0)
        with open(TOKEN_PICKLE_FILE, "wb") as token:
            pickle.dump(credentials, token)

    # After getting valid credentials, fetch and save user info
    try:
        service = googleapiclient.discovery.build('oauth2', 'v2', credentials=credentials)
        user_info = service.userinfo().get().execute()
        
        # Save the user info to a file for the frontend to access
        with open('user_info.json', 'w') as f:
            json.dump({'name': user_info.get('name'), 'picture': user_info.get('picture')}, f)
        print(f"✅ Authenticated as: {user_info.get('name')}")
    except Exception as e:
        print(f"⚠️ Could not fetch user profile info: {e}")
        # If it fails, ensure no old user_info file is left
        if os.path.exists('user_info.json'):
            os.remove('user_info.json')

    return googleapiclient.discovery.build("youtube", "v3", credentials=credentials)

# In video_creator.py

def upload_video(youtube, video_file, title, description, tags, category_id="22", privacy_status="public", publish_at=None):
    """
    Uploads a video to YouTube.
    """
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": str(category_id)
        },
        "status": {"privacyStatus": privacy_status}
    }

    if publish_at:
        body["status"]["privacyStatus"] = "private"
        body["status"]["publishAt"] = publish_at
        print(f"SCHEDULING video to be published at: {publish_at}")
    
    request = youtube.videos().insert(
        part=",".join(body.keys()),
        body=body,
        media_body=googleapiclient.http.MediaFileUpload(video_file, chunksize=-1, resumable=True)
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status: 
            print(f"Uploading... {int(status.progress() * 100)}%")
    
    msg = "scheduled" if publish_at else "uploaded"
    print(f"✅ Video {msg}! Video ID: {response['id']}")
    return response['id']
    