# Orb — pure voice chatbot

No chat panel, no buttons after launch. Just a glowing animated orb in the
center of the screen. Tap once to wake it up (mic permission), then it
listens continuously — talk, it thinks, it replies out loud, and goes back
to listening automatically.

## States (color + motion coded)
- **Idle / Listening** — cyan/purple/green breathing blob, reacts to your mic
  amplitude while you talk
- **Thinking** — amber pulse with fast orbiting particles while waiting on Gemini
- **Speaking** — pink/blue blob that pulses in sync with the reply's audio

## Local run
```
pip install -r requirements.txt
export GEMINI_API_KEY=your_key_here
python app.py
```
Open `http://localhost:5000`. Use Chrome or Edge (Web Speech API support
required — Safari/Firefox support is limited).

## Railway deploy (same as your usual flow)
1. Push this folder to a new GitHub repo
2. Railway → New Project → Deploy from GitHub repo
3. Variables tab → add `GEMINI_API_KEY` = your key
4. Optional: `VOICE_NAME` — pick a Gemini voice (Kore, Puck, Charon, Leda,
   Fenrir, Aoede...). Defaults to Kore.
5. Railway auto-detects the `Procfile` and deploys with gunicorn

## Notes
- Mic access requires HTTPS in production — Railway gives you that by default.
- Conversation history is kept in server memory per process (resets on
  restart/redeploy). Fine for a single-user demo; swap for a session-based
  store if you need multi-user support later.
- If the browser blocks autoplay of the reply audio the first time, that's
  why there's a "tap to wake" gate — it satisfies the browser's user-gesture
  requirement for audio.
