# DDLC sounds for the Mittens resign popup (optional)

The "Just Arona." popup can use three Doki Doki Literature Club sounds. They are **not
included in this repository**: they belong to Team Salvato. If you host the bot and want
them, take them from your own copy of the game.

| File in this folder | Played when                  |
|---------------------|------------------------------|
| `hover.ogg`         | the popup appears            |
| `select.ogg`        | the popup is closed          |
| `m1.ogg`            | loops while the popup is up ("Just Monika.") |

Without them the popup still works: it appears silently and closes with the normal click sound.

## Steps

1. Download DDLC (free) from https://ddlc.moe and unpack it.
2. Extract the game's audio archive, for example with `unrpa`:

       pip install unrpa
       unrpa -mp ddlc-audio "<DDLC folder>/game/audio.rpa"

3. Find `hover.ogg`, `select.ogg` (GUI sounds) and `m1.ogg` (music) in `ddlc-audio` and copy them into
   this folder (`activity/board/ddlc/`).
4. Rebuild the Activity so they are copied to `activity/web/ddlc/`:

       bash activity/build-web.sh

Team Salvato's rules for fan content: https://teamsalvato.com/ip-guidelines

Please keep these files out of git (`.gitignore` already covers them).
