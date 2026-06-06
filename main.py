import wx
import os
import sys
import threading
import queue
import json
import numpy as np
import pyaudio
from faster_whisper import WhisperModel
from openai import OpenAI

# Audio configuration
CHUNK = 1024
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 16000

def get_resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for Nix """
    # 1. For config, prompt, and outputs, check user's config directory first
    if relative_path in ["config.json", "prompt.md", "output.md", "transcription.md"]:
        user_config_dir = os.path.expanduser("~/.config/stream-to-text")
        user_path = os.path.join(user_config_dir, relative_path)
        
        if os.path.exists(user_path):
            return user_path
            
        # For outputs, we just want the path in the config dir even if it doesn't exist yet
        if relative_path in ["output.md", "transcription.md"]:
            os.makedirs(user_config_dir, exist_ok=True)
            return user_path

        # For config/prompt, if it doesn't exist, we might need to copy it from the bundle
        base_path = os.path.dirname(os.path.abspath(__file__))
        bundle_path = os.path.join(base_path, relative_path)
        
        if os.path.exists(bundle_path):
            # Try to initialize user config if it's missing
            try:
                os.makedirs(user_config_dir, exist_ok=True)
                import shutil
                shutil.copy2(bundle_path, user_path)
                print(f"Initialized user config: {user_path}")
                return user_path
            except Exception as e:
                print(f"Could not initialize user config, using bundle: {e}")
                return bundle_path

    # 2. Check current working directory (for dev/local use)
    if os.path.exists(relative_path):
        return os.path.abspath(relative_path)
    
    # 3. Check directory where the script is located (Nix store)
    base_path = os.path.dirname(os.path.abspath(__file__))
    resource_path = os.path.join(base_path, relative_path)
    if os.path.exists(resource_path):
        return resource_path
    
    # 4. Fallback
    return relative_path

class VoiceInputFrame(wx.Frame):
    def __init__(self):
        super().__init__(parent=None, id=wx.ID_ANY, title="Voice Input", 
                         style=wx.STAY_ON_TOP | wx.FRAME_NO_TASKBAR | wx.NO_BORDER)
        
        # Load config first
        try:
            config_path = get_resource_path("config.json")
            with open(config_path, "r") as f:
                self.config = json.load(f)
        except Exception as e:
            print(f"Error loading config: {e}")
            self.config = {"whisper_model": "medium", "api_base": "http://localhost:11434/v1", "api_key": "", "model": "llama3"}

        self.SetBackgroundColour(wx.Colour(0, 0, 0))
        self.panel = wx.Panel(self)
        self.panel.SetBackgroundColour(wx.Colour(0, 0, 0))
        
        self.main_sizer = wx.BoxSizer(wx.VERTICAL)
        
        # Header Row
        header_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.icon_on = get_resource_path("mic_on.png")
        self.icon_off = get_resource_path("mic_off.png")
        
        # Mic Icon as a clickable button
        if os.path.exists(self.icon_on):
            self.bmp_on = wx.Bitmap(self.icon_on, wx.BITMAP_TYPE_ANY)
            self.bmp_off = wx.Bitmap(self.icon_off, wx.BITMAP_TYPE_ANY) if os.path.exists(self.icon_off) else self.bmp_on
            
            self.mic_btn = wx.BitmapButton(self.panel, bitmap=self.bmp_on, style=wx.NO_BORDER)
            self.mic_btn.SetBackgroundColour(wx.Colour(0, 0, 0))
            self.mic_btn.Bind(wx.EVT_BUTTON, self.on_mic_click)
            header_sizer.Add(self.mic_btn, 0, wx.ALL | wx.CENTER, 10)
        
        self.status_text = wx.StaticText(self.panel, label="Voice input, Press spacebar to stop and process")
        self.status_text.SetForegroundColour(wx.Colour(224, 224, 224)) 
        font = self.status_text.GetFont()
        font.SetPointSize(12)
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        self.status_text.SetFont(font)
        header_sizer.Add(self.status_text, 0, wx.ALL | wx.CENTER, 10)
        self.main_sizer.Add(header_sizer, 0, wx.EXPAND)
        
        # Transcript Area
        self.display_ctrl = wx.TextCtrl(self.panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.NO_BORDER | wx.TE_RICH)
        self.display_ctrl.SetBackgroundColour(wx.Colour(20, 20, 20))
        self.display_ctrl.SetForegroundColour(wx.Colour(200, 200, 200))
        self.display_ctrl.SetMinSize((-1, 150))
        self.main_sizer.Add(self.display_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        
        # Buttons
        self.button_sizer = wx.BoxSizer(wx.HORIZONTAL)
        
        delete_icon = get_resource_path("delete.png")
        if os.path.exists(delete_icon):
            bmp_delete = wx.Bitmap(delete_icon, wx.BITMAP_TYPE_PNG)
            self.clear_btn = wx.BitmapButton(self.panel, bitmap=bmp_delete, style=wx.NO_BORDER)
            self.clear_btn.SetBackgroundColour(wx.Colour(0, 0, 0))
        else:
            self.clear_btn = wx.Button(self.panel, label="Clear")
        self.clear_btn.Bind(wx.EVT_BUTTON, self.on_clear)
        self.button_sizer.Add(self.clear_btn, 0, wx.ALL, 5)
        
        self.button_sizer.AddStretchSpacer()
        
        copy_icon = get_resource_path("copy.png")
        if os.path.exists(copy_icon):
            bmp_copy = wx.Bitmap(copy_icon, wx.BITMAP_TYPE_PNG)
            self.copy_btn = wx.BitmapButton(self.panel, bitmap=bmp_copy, style=wx.NO_BORDER)
            self.copy_btn.SetBackgroundColour(wx.Colour(0, 0, 0))
        else:
            self.copy_btn = wx.Button(self.panel, label="Copy")
        self.copy_btn.Bind(wx.EVT_BUTTON, self.on_copy)
        self.button_sizer.Add(self.copy_btn, 0, wx.ALL, 5)
        
        self.main_sizer.Add(self.button_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 5)
        self.button_sizer.ShowItems(False)
        
        self.panel.SetSizer(self.main_sizer)
        self.SetSize((1350, 300))
        
        dw, dh = wx.DisplaySize()
        self.SetPosition((int((dw - 1350) / 2), int(dh * 3 / 4 - 150)))
        
        self.Show()

        # Whisper Model
        model_size = self.config.get("whisper_model", "medium")
        print(f"Loading Whisper Model: {model_size} (device=auto)...")
        
        # Determine model download root
        default_model_dir = os.path.expanduser("~/.cache/stream-to-text/whisper_models")
        if not os.path.exists(default_model_dir):
            try:
                os.makedirs(default_model_dir, exist_ok=True)
                download_root = default_model_dir
            except:
                download_root = ".whisper_models" # fallback to CWD
        else:
            download_root = default_model_dir

        self.model = WhisperModel(model_size, device="auto", compute_type="int8", download_root=download_root)
        
        # State
        self.is_listening = False
        self.is_processing = False
        self.has_result = False
        self.audio_queue = queue.Queue()
        self.full_transcript_list = []
        
        self.p = pyaudio.PyAudio()
        self.stream = None
        self.start_listening()

        self.worker_thread = threading.Thread(target=self.transcribe_worker, daemon=True)
        self.worker_thread.start()

        # Keyboard listener - bind to panel to catch even when textctrl has focus
        self.panel.Bind(wx.EVT_CHAR_HOOK, self.on_key_event)

    def start_listening(self):
        if self.is_listening or self.is_processing: return
        self.is_listening = True
        self.has_result = False
        self.full_transcript_list = []
        
        wx.CallAfter(self.status_text.SetLabel, "Voice input, Press spacebar to stop and process")
        wx.CallAfter(self.display_ctrl.SetValue, "")
        wx.CallAfter(self.button_sizer.ShowItems, False)
        wx.CallAfter(self.panel.Layout)
        
        if hasattr(self, 'mic_btn'):
            wx.CallAfter(self.mic_btn.SetBitmap, self.bmp_on)
            
        if self.stream: self.stream.close()
        self.stream = self.p.open(format=FORMAT, channels=CHANNELS, rate=RATE, input=True,
                                  frames_per_buffer=CHUNK, stream_callback=self.audio_callback)

    def audio_callback(self, in_data, frame_count, time_info, status):
        if self.is_listening: self.audio_queue.put(in_data)
        return (None, pyaudio.paContinue)

    def transcribe_worker(self):
        audio_history = []
        while True:
            try:
                try:
                    data = self.audio_queue.get(timeout=0.1)
                    audio_history.append(np.frombuffer(data, dtype=np.int16))
                    while not self.audio_queue.empty():
                        data = self.audio_queue.get_nowait()
                        audio_history.append(np.frombuffer(data, dtype=np.int16))
                except queue.Empty:
                    if not self.is_listening: audio_history = []
                    continue

                if not self.is_listening: continue

                if len(audio_history) >= (RATE / CHUNK * 1.0):
                    full_audio = np.concatenate(audio_history).astype(np.float32) / 32768.0
                    peak = np.abs(full_audio).max()
                    if peak > 0.01: full_audio = full_audio * (0.9 / peak)
                    
                    segments, _ = self.model.transcribe(
                        full_audio, beam_size=2, language="en", vad_filter=True,
                        vad_parameters=dict(min_silence_duration_ms=500)
                    )
                    
                    temp_transcript = []
                    for segment in segments:
                        txt = segment.text.strip()
                        if txt:
                            temp_transcript.append(txt)
                    
                    if temp_transcript:
                        self.full_transcript_list = temp_transcript
                        wx.CallAfter(self.display_ctrl.SetValue, " ".join(self.full_transcript_list))
                        wx.CallAfter(self.display_ctrl.ShowPosition, self.display_ctrl.GetLastPosition())

            except Exception as e:
                print(f"Transcription error: {e}")
                continue

    def on_key_event(self, event):
        keycode = event.GetKeyCode()
        if keycode == wx.WXK_ESCAPE: os._exit(0)
        elif keycode == wx.WXK_SPACE:
            self.toggle_session()
        else: event.Skip()

    def on_mic_click(self, event):
        self.toggle_session()

    def toggle_session(self):
        if self.is_listening:
            self.finalize_transcription()
        elif not self.is_processing:
            self.start_listening()

    def finalize_transcription(self):
        if not self.is_listening: return
        self.is_listening = False; self.is_processing = True
        wx.CallAfter(self.status_text.SetLabel, "Processing...")
        
        if hasattr(self, 'mic_btn'):
            wx.CallAfter(self.mic_btn.SetBitmap, self.bmp_off)
            
        if self.stream: self.stream.stop_stream()
        threading.Thread(target=self.process_with_llm, daemon=True).start()

    def process_with_llm(self):
        raw_text = " ".join(self.full_transcript_list)
        if not raw_text:
            wx.CallAfter(self.status_text.SetLabel, "No input detected.")
            self.is_processing = False; self.has_result = True
            wx.CallAfter(self.button_sizer.ShowItems, True); wx.CallAfter(self.panel.Layout)
            return
        try:
            prompt_path = get_resource_path("prompt.md")
            with open(prompt_path, "r") as f: system_prompt = f.read()
            client = OpenAI(base_url=self.config["api_base"], api_key=self.config["api_key"])
            response = client.chat.completions.create(model=self.config["model"],
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": raw_text}])
            plan = response.choices[0].message.content
            
            # Save to user config directory
            output_path = get_resource_path("output.md")
            transcription_path = get_resource_path("transcription.md")
            
            with open(output_path, "w") as f: f.write(plan)
            with open(transcription_path, "w") as f: f.write(raw_text)
            
            wx.CallAfter(self.status_text.SetLabel, "Plan Generated & Copied (Space to Record Again)")
            wx.CallAfter(self.display_ctrl.SetValue, plan)
            wx.CallAfter(self.button_sizer.ShowItems, True); wx.CallAfter(self.panel.Layout)
            wx.CallAfter(self.copy_to_clipboard, plan)
        except Exception as e:
            wx.CallAfter(self.status_text.SetLabel, "Processing Error")
            wx.CallAfter(self.display_ctrl.SetValue, f"Error: {e}")
            wx.CallAfter(self.button_sizer.ShowItems, True); wx.CallAfter(self.panel.Layout)
        self.is_processing = False; self.has_result = True

    def on_clear(self, event):
        self.display_ctrl.SetValue(""); self.full_transcript_list = []
        if not self.is_listening:
            self.has_result = False; self.button_sizer.ShowItems(False)
            self.panel.Layout(); self.status_text.SetLabel("Cleared (Space to Record)")

    def on_copy(self, event):
        self.copy_to_clipboard(self.display_ctrl.GetValue())
        self.status_text.SetLabel("Copied to Clipboard!")

    def copy_to_clipboard(self, text):
        if not wx.TheClipboard.IsOpened():
            data = wx.TextDataObject(); data.SetText(text)
            wx.TheClipboard.Open(); wx.TheClipboard.SetData(data); wx.TheClipboard.Close()

if __name__ == '__main__':
    app = wx.App(); frame = VoiceInputFrame(); app.MainLoop()
