# Donna app

Donna, your Personal OS, on your Android phone, from anywhere:

- **Today**: is your PC on, your briefing, the last 24 hours (time by category and project),
  reminders and to-dos. **Get ready for work** turns on work mode, opens your work apps and loads
  the model, so the PC is ready when you sit down.
- **Projects**: what each is, its GitHub link, when you last worked on it, what's in progress and
  what's next.
- **Donna**: chat with her as you would at the desk ("what's next on shop-app", "pause music",
  "remind me at 6 to call mum").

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
| `test/` | the protocol against Personal OS's own test vector, the state with a fake Supabase, every screen rendered |
