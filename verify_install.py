"""Check the shipped app files without reading settings, keys or voice data."""
from pathlib import Path
from sys import exit
root=Path(__file__).resolve().parent
required=['bailian_asr.py','asr_words.py','game_buddy.py','companion.py','reactions.py','app.py','launcher.py','core.py','audio.py','platform_win.py','hotkeys.py','livestream.py','stage.html','bailian_tts.py','speech_ui.py','voice_memory.py','seven_chat.py','standalone_voice.py','voice_worker.py','secret_store.py','memory_store.py','memory_ui.py','assets/idle-static.png','requirements.txt']
from reactions import DOLL_CLIPS
for mode in [*DOLL_CLIPS,'idle','think','talk','happy','surprise','sleep','boba','hair','shy','angry','laugh','deadpan','peek','popcorn','wave','heart','stretch','read','console','photo','cheer','sing','listen','nod','shake','puzzled','pat','lift','wiggle','land','hurt','cry','dream','yawn','nap','wake']:
    required.extend([f'assets/hd/{mode}.webp',f'assets/{mode}.webm',f'assets/desktop/{mode}.png'])
missing=[name for name in required if not (root/name).is_file() or (root/name).stat().st_size==0]
if missing:
    print("Incomplete installation; missing or empty files:")
    for name in missing:print("  "+name)
    print("Extract the complete archive to this folder, with its assets subfolder.")
    exit(2)
print("Nuanxi 0.6.0-dev files OK.")
