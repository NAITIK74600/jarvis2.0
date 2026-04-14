"""
Smart Tools for JARVIS — Jokes, Timer, Calculator, Weather, Music, System Health, Fun Facts, Daily Briefing
"""
import os
import sys
import time
import math
import random
import re
import threading
import subprocess

try:
    from langchain_core.tools import tool
except ImportError:
    from langchain.tools import tool


def _web_log(msg, tag="info"):
    try:
        from tools.expo_demo_tools import _web_log as wl
        wl(msg, tag)
    except Exception:
        print(msg)


def _speak(text, blocking=False):
    try:
        from tools.expo_demo_tools import _speak as sp
        sp(text, blocking)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  JOKES
# ══════════════════════════════════════════════════════════════════════════════

_jokes_hi = [
    "Teacher: Tum school kyu nahi aaye? Student: Sir sapna aa raha tha! Teacher: Toh? Student: Aap bhi the usme, jaane nahi diya! 😂",
    "Doctor: Aapko roz subah daudna hoga. Patient: Lekin main night shift karta hun! Doctor: Toh raat ko daudna! 🏃",
    "Pappu: Papa mujhe acting karni hai. Papa: Beta pehle padhai kar. Pappu: Yahi toh act kar raha hun! 😂",
    "Wife: Tum mujhse pyaar karte ho? Husband: Haan! Wife: Kitna? Husband: Jitna WiFi ka signal hota hai... kabhi full kabhi zero! 📶",
    "Student: Sir Newton ne gravity kaise discover ki? Teacher: Sar pe seb gira tha. Student: Agar nariyal girta toh? Teacher: Toh gravity ke saath hospital bhi discover hota! 🥥",
    "Santa: Mere ghar me 3 TV hain. Banta: Toh? Santa: Ek pe match, ek pe news, ek pe wife ka serial. Aur main bahar bench pe baitha hun! 📺",
    "Bachcha: Mummy wo uncle kaun hain jo daily hamare ghar aate hain? Mummy: Beta wo tumhare papa hain, office late jaate hain! 😂",
    "Doctor: 30 din tak fast karna padega. Patient: Bas 30 din? Doctor: Haan, phir next month dekhenge! 🤣",
    "Ladki: Tum mere bina kya karoge? Boy: Paisa bachaunga! 💰",
    "Teacher: Agar duniya gol hai toh log girte kyu nahi? Student: Sir, mehengaai ne sabko zameen se chipka ke rakha hai! 🌍",
]

_jokes_en = [
    "Why don't scientists trust atoms? Because they make up everything! ⚛️",
    "Why did the scarecrow win an award? He was outstanding in his field! 🌾",
    "I told my wife she was drawing her eyebrows too high. She looked surprised! 😮",
    "What do you call a fake noodle? An impasta! 🍝",
    "Why don't eggs tell jokes? They'd crack each other up! 🥚",
    "What did the ocean say to the beach? Nothing, it just waved! 🌊",
    "Why did the bicycle fall over? Because it was two-tired! 🚲",
    "What do you call a bear with no teeth? A gummy bear! 🐻",
    "Why did the math book look so sad? Because it had too many problems! 📚",
    "What do you call a sleeping dinosaur? A dino-snore! 🦕",
]


@tool
def tell_joke(language: str = "hindi") -> str:
    """Tell a random funny joke. Language: hindi or english.
    Use when asked: 'joke sunao', 'tell a joke', 'mazak sunao', 'hansi wala batao'."""
    lang = language.strip().lower()
    if lang in ('hindi', 'hi', 'hinglish'):
        joke = random.choice(_jokes_hi)
    else:
        joke = random.choice(_jokes_en)
    return joke


# ══════════════════════════════════════════════════════════════════════════════
#  TIMER / ALARM
# ══════════════════════════════════════════════════════════════════════════════

_active_timers = {}
_timer_counter = 0


def _timer_done(timer_id, label):
    _web_log(f"⏰ TIMER '{label}' complete! Time's up!", "warning")
    _speak(f"Sir, {label} ka timer complete ho gaya!", blocking=False)
    _active_timers.pop(timer_id, None)


@tool
def set_timer(duration: str = "60") -> str:
    """Set a countdown timer in seconds. Examples: '60', '5 min', '1 hour'.
    Use when asked: 'timer lagao', 'set timer 5 minutes', '2 minute ka alarm'."""
    global _timer_counter
    try:
        d = duration.strip().lower()
        seconds = 0
        try:
            seconds = float(d)
        except ValueError:
            m = re.search(r'(\d+)\s*(min|minute|minutes|m)\b', d)
            h = re.search(r'(\d+)\s*(hour|hours|hr|h)\b', d)
            s = re.search(r'(\d+)\s*(sec|second|seconds|s)\b', d)
            if m:
                seconds += int(m.group(1)) * 60
            if h:
                seconds += int(h.group(1)) * 3600
            if s:
                seconds += int(s.group(1))

        if seconds <= 0:
            return "Please provide a positive duration. Example: '60' for 1 minute."

        _timer_counter += 1
        tid = _timer_counter
        label = f"Timer-{tid}"

        t = threading.Timer(seconds, _timer_done, args=(tid, label))
        t.daemon = True
        t.start()
        _active_timers[tid] = {'timer': t, 'label': label, 'seconds': seconds, 'started': time.time()}

        if seconds >= 3600:
            dur_str = f"{seconds / 3600:.1f} hours"
        elif seconds >= 60:
            dur_str = f"{seconds / 60:.0f} minutes"
        else:
            dur_str = f"{seconds:.0f} seconds"

        return f"⏱️ Timer set for {dur_str}. I'll alert you when done!"
    except Exception as e:
        return f"Timer error: {e}"


@tool
def cancel_timer(timer_id: str = "all") -> str:
    """Cancel active timers. Use 'all' or a timer number.
    Use when asked: 'timer cancel karo', 'stop timer'."""
    if timer_id.strip().lower() == 'all':
        for info in _active_timers.values():
            info['timer'].cancel()
        count = len(_active_timers)
        _active_timers.clear()
        return f"Cancelled {count} timer(s)."
    try:
        tid = int(timer_id)
        if tid in _active_timers:
            _active_timers[tid]['timer'].cancel()
            del _active_timers[tid]
            return f"Timer-{tid} cancelled."
        return f"Timer-{tid} not found."
    except Exception:
        return "Invalid timer ID. Use a number or 'all'."


@tool
def list_timers(_: str = "") -> str:
    """Show all active timers.
    Use when asked: 'kitne timer hain', 'show timers', 'timer list'."""
    if not _active_timers:
        return "No active timers."
    lines = []
    now = time.time()
    for tid, info in _active_timers.items():
        elapsed = now - info['started']
        remaining = max(0, info['seconds'] - elapsed)
        if remaining >= 60:
            rem_str = f"{remaining / 60:.0f}m left"
        else:
            rem_str = f"{remaining:.0f}s left"
        lines.append(f"⏱️ {info['label']}: {rem_str}")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
#  CALCULATOR
# ══════════════════════════════════════════════════════════════════════════════

_SAFE_MATH = {
    'abs': abs, 'round': round, 'min': min, 'max': max,
    'int': int, 'float': float,
    'sqrt': math.sqrt, 'sin': math.sin, 'cos': math.cos, 'tan': math.tan,
    'log': math.log, 'log10': math.log10, 'log2': math.log2,
    'pi': math.pi, 'e': math.e, 'pow': pow,
    'ceil': math.ceil, 'floor': math.floor,
    'factorial': math.factorial, 'gcd': math.gcd,
}


@tool
def calculate(expression: str) -> str:
    """Calculate a math expression safely. Examples: '2+3*4', 'sqrt(144)', '2**10'.
    Use when asked: 'calculate karo', 'kitna hoga', 'math solve karo'."""
    try:
        expr = expression.strip()
        # Validate: only allow safe function names
        for match in re.finditer(r'([a-zA-Z_]\w*)', expr):
            name = match.group(1)
            if name not in _SAFE_MATH:
                return f"Unknown: '{name}'. Available: {', '.join(sorted(k for k in _SAFE_MATH if isinstance(_SAFE_MATH[k], type) or callable(_SAFE_MATH[k])))}"
        result = eval(expr, {"__builtins__": {}}, _SAFE_MATH)
        return f"{expr} = {result}"
    except ZeroDivisionError:
        return "Error: Division by zero!"
    except Exception as e:
        return f"Calculation error: {e}"


# ══════════════════════════════════════════════════════════════════════════════
#  FREE WEATHER (wttr.in — no API key needed)
# ══════════════════════════════════════════════════════════════════════════════

@tool
def free_weather(city: str = "chandigarh") -> str:
    """Get current weather (free, no API key). City name as input.
    Use when asked: 'mausam batao', 'weather kya hai', 'chandigarh weather'."""
    import requests
    try:
        city = city.strip() or "chandigarh"
        r = requests.get(
            f"https://wttr.in/{city}?format=%C+%t+%h+%w",
            headers={"User-Agent": "curl/7.68.0"},
            timeout=8,
        )
        if r.status_code == 200 and r.text.strip():
            return f"🌤️ {city.title()} weather: {r.text.strip()}"
        return f"Weather data not available for '{city}'."
    except Exception as e:
        return f"Weather fetch failed: {e}"


# ══════════════════════════════════════════════════════════════════════════════
#  SYSTEM HEALTH
# ══════════════════════════════════════════════════════════════════════════════

@tool
def system_health(_: str = "") -> str:
    """Raspberry Pi system health: CPU temp, load, RAM, disk, uptime.
    Use when asked: 'system health', 'pi ka status', 'CPU temp kitna hai'."""
    lines = []
    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            temp = int(f.read().strip()) / 1000
        lines.append(f"🌡️ CPU: {temp:.1f}°C {'🔥' if temp > 70 else '✅'}")
    except Exception:
        lines.append("🌡️ CPU Temp: N/A")

    try:
        load = os.getloadavg()
        lines.append(f"⚡ Load: {load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}")
    except Exception:
        pass

    try:
        with open('/proc/meminfo') as f:
            meminfo = f.read()
        total = int(re.search(r'MemTotal:\s+(\d+)', meminfo).group(1)) / 1024
        avail = int(re.search(r'MemAvailable:\s+(\d+)', meminfo).group(1)) / 1024
        used = total - avail
        lines.append(f"🧠 RAM: {used:.0f}/{total:.0f} MB ({used / total * 100:.0f}%)")
    except Exception:
        pass

    try:
        st = os.statvfs('/')
        total_gb = st.f_blocks * st.f_frsize / (1024 ** 3)
        free_gb = st.f_bavail * st.f_frsize / (1024 ** 3)
        used_gb = total_gb - free_gb
        lines.append(f"💾 Disk: {used_gb:.1f}/{total_gb:.1f} GB ({used_gb / total_gb * 100:.0f}%)")
    except Exception:
        pass

    try:
        with open('/proc/uptime') as f:
            up_sec = float(f.read().split()[0])
        h = int(up_sec // 3600)
        m = int((up_sec % 3600) // 60)
        lines.append(f"⏱️ Uptime: {h}h {m}m")
    except Exception:
        pass

    return "\n".join(lines) if lines else "System health info not available."


# ══════════════════════════════════════════════════════════════════════════════
#  FUN FACTS
# ══════════════════════════════════════════════════════════════════════════════

_facts = [
    "🧠 Honey never spoils. 3000-year-old honey from Egyptian tombs was still edible!",
    "🐙 An octopus has three hearts and blue blood!",
    "⚡ Lightning is 5 times hotter than the sun's surface!",
    "🦷 Sharks grow over 20,000 teeth in their lifetime!",
    "🌍 Earth's core is as hot as the sun's surface — about 5,500°C!",
    "💡 The inventor of the Pringles can is buried in one!",
    "🐝 A bee flies ~90,000 miles to make one pound of honey!",
    "🌊 There's more water in the atmosphere than in all rivers combined!",
    "🧬 Bananas share about 60% of their DNA with humans!",
    "🚀 A day on Venus is longer than a year on Venus!",
    "🐈 Cats have 20+ vocalizations — their purr can help heal bones!",
    "🌙 The Moon drifts away from Earth at 3.8 cm per year!",
    "🦑 The giant squid's eyes are up to 27 cm across — the largest in nature!",
    "🧊 Hot water freezes faster than cold water — the Mpemba effect!",
    "🐜 All ants on Earth weigh roughly as much as all humans!",
    "🧲 A neutron star is so dense that a teaspoon would weigh 6 billion tonnes!",
    "🦈 Sharks are older than trees — they've existed for 400 million years!",
    "🌈 It's impossible to hum while holding your nose!",
    "🎵 The shortest war in history lasted 38-45 minutes (Anglo-Zanzibar War, 1896)!",
    "🐸 A group of flamingos is called a 'flamboyance'!",
]


@tool
def fun_fact(_: str = "") -> str:
    """Tell a random fun/science fact.
    Use when asked: 'fact batao', 'kuch interesting batao', 'tell me a fact'."""
    return random.choice(_facts)


# ══════════════════════════════════════════════════════════════════════════════
#  MUSIC PLAYER
# ══════════════════════════════════════════════════════════════════════════════

_music_process = None


@tool
def play_music(query: str = "") -> str:
    """Play audio from ~/Music/. Provide filename or part of name.
    Use when asked: 'music bajao', 'play song', 'gaana laga do'."""
    global _music_process
    try:
        if _music_process and _music_process.poll() is None:
            _music_process.terminate()
            _music_process = None

        query = query.strip()
        if query.lower() in ('stop', 'band karo', 'ruko'):
            return "🔇 Music stopped."

        search_dirs = [os.path.expanduser('~/Music'), '/tmp']
        all_audio = []
        for d in search_dirs:
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                if f.lower().endswith(('.mp3', '.wav', '.ogg', '.m4a', '.flac')):
                    all_audio.append(os.path.join(d, f))

        if not query and not all_audio:
            return "No audio files found. Copy .mp3/.wav files to ~/Music/ folder."

        if not query and all_audio:
            chosen = random.choice(all_audio)
        else:
            matches = [f for f in all_audio if query.lower() in os.path.basename(f).lower()]
            if not matches:
                names = [os.path.basename(f) for f in all_audio[:10]]
                return f"No match for '{query}'. Available: {', '.join(names) if names else 'none'}"
            chosen = matches[0]

        name = os.path.basename(chosen)
        if chosen.lower().endswith('.mp3'):
            _music_process = subprocess.Popen(
                ['mpg123', '-q', chosen],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        else:
            _music_process = subprocess.Popen(
                ['aplay', '-q', chosen],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        return f"🎵 Now playing: {name}"
    except FileNotFoundError:
        return "Audio player not found. Install: sudo apt install mpg123"
    except Exception as e:
        return f"Music error: {e}"


@tool
def stop_music(_: str = "") -> str:
    """Stop currently playing music.
    Use when asked: 'music band karo', 'stop music', 'gaana roko'."""
    global _music_process
    if _music_process and _music_process.poll() is None:
        _music_process.terminate()
        _music_process = None
        return "🔇 Music stopped."
    _music_process = None
    return "No music is playing."


# ══════════════════════════════════════════════════════════════════════════════
#  DAILY BRIEFING
# ══════════════════════════════════════════════════════════════════════════════

@tool
def daily_briefing(_: str = "") -> str:
    """Morning/daily briefing: time, weather, sensors, system status.
    Use when asked: 'morning brief', 'aaj ka update', 'daily brief do', 'subah ki report'."""
    parts = []

    parts.append(f"📅 {time.strftime('%I:%M %p, %A %d %B %Y')}")

    try:
        import requests
        r = requests.get(
            "https://wttr.in/chandigarh?format=%C+%t+%h",
            headers={"User-Agent": "curl/7.68.0"},
            timeout=5,
        )
        if r.status_code == 200:
            parts.append(f"🌤️ Chandigarh: {r.text.strip()}")
    except Exception:
        pass

    try:
        import web_ui
        if web_ui.sensor_manager:
            readings = web_ui.sensor_manager.get_all_readings()
            t = readings.get('temperature_c')
            h = readings.get('humidity_percent')
            d = readings.get('distance_cm')
            if t is not None:
                parts.append(f"🌡️ Room: {t:.1f}°C, Humidity: {h:.0f}%")
            if d is not None:
                parts.append(f"📏 Nearest object: {d:.0f}cm")
    except Exception:
        pass

    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            cpu_temp = int(f.read().strip()) / 1000
        parts.append(f"🖥️ CPU: {cpu_temp:.1f}°C")
    except Exception:
        pass

    try:
        with open('/proc/uptime') as f:
            up = float(f.read().split()[0])
        parts.append(f"⏱️ Uptime: {int(up // 3600)}h {int((up % 3600) // 60)}m")
    except Exception:
        pass

    return "\n".join(parts) if parts else "Daily briefing not available."


# ══════════════════════════════════════════════════════════════════════════════
#  EXPORTS
# ══════════════════════════════════════════════════════════════════════════════

def get_smart_tools():
    """Return all smart tools as a list."""
    return [
        tell_joke, set_timer, cancel_timer, list_timers,
        calculate, free_weather, system_health, fun_fact,
        play_music, stop_music, daily_briefing,
    ]
