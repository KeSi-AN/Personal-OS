# Donna app

Donna, your Personal OS, on your Android phone, from anywhere:

- **Today**: is your PC on (and its battery), and its controls with a tap, no words needed:
  - **mode**: work, gaming, chill; **take a break** (5 min to an hour: Donna goes quiet and
    won't nudge you), or no nudges for 30 minutes
  - **music**: what's playing, previous, play/pause, next; **volume** slider and mute
  - **lock** the PC, **capture** on/off, **keep the model on the GPU**, **sync projects**
  - **get ready for work**: work mode, your work apps, the model loaded
  - a **reminder** (in 10 min to 2 h, or at a time) or a **to-do** (in a project)

  then your briefing, the last 24 hours (time by category and project), and what's coming up:
  cancel a reminder or tick off a to-do from the list.
- **Donna** (the middle tab): chat with her as you would at the desk ("what's next on
  shop-app", "remind me at 6 to call mum").
- **Projects**: what each is, its GitHub link, when you last worked on it, what's in progress and
  what's next; **resume** it on the PC (its sources reopened), add a **to-do** or a **note**.

With the PC off you still see its last copy (the app says how old it is); chat and work mode need
it on. Everything goes through your own Supabase project, end-to-end encrypted: see
[docs/RELAY.md](../docs/RELAY.md).

## Set up (once)

1. Make a free Supabase project at supabase.com (a new one, not shop_app's).
2. On the PC: `uv run personal-os relay sql`, paste the output into the project's SQL Editor and
   run it.
3. `uv run personal-os relay setup`: paste the Project URL and the publishable key (Project
   Settings → API). It shows a QR code.
4. Install the app (below), open it, **Scan the code**.

## Build and install

```powershell
cd mobile
flutter test
flutter build apk --release
adb install -r build\app\outputs\flutter-apk\app-release.apk
```

The release APK is signed with the debug key, which is fine for installing on your own phone;
a Play Store build needs a release key (see shop_app's `android/key.properties` setup).

## Code

| | |
|---|---|
| `lib/relay/` | the protocol: keys and sealing (`crypto.dart`), the pairing (`link.dart`), Supabase calls (`api.dart`), what's kept on the phone (`store.dart`) |
| `lib/state/` | `RelayCubit` (pairing, the PC's copies, the cache), `ChatCubit` (messages, polled every 3 s while open) |
| `lib/ui/` | the pair, Today, Projects and chat screens |
| `lib/ui/controls.dart` | the taps: mode, break, music, volume, PC switches, reminder and to-do dialogs |
| `tool/make_icon.py` | draws the app icon (`uv run python mobile/tool/make_icon.py` from Personal-OS) |
| `test/` | the protocol against Personal OS's own test vector, the state and taps with a fake Supabase and PC, every screen rendered |
