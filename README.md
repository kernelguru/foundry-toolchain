# Foundry Toolchain

Baut den `Projects/Toolchain`-Ordner für [Foundry/Henge](https://github.com/Tomba247/Henge)
**ohne eigenen Mac**: Ein GitHub-macOS-Runner führt mit echtem Xcode das Original-`make_toolchain.sh` aus.
Dazu kommen nbash, install und gnumake (Schritt 3), die opt/-Extras (Schritt 4) und auf Wunsch Claude Code (macOS arm64) für den Claude-Tab. Der fertige Zip
geht direkt an einen kleinen Docker-Container bei dir zu Hause. Dort lädst du ihn auf dem iPhone und
findest auch die Installationsanleitung.

```
GitHub Actions (xcode-27)  ──Zip in 64-MB-Teilen, Bearer-Token──▶  Container (/api/receive)  ──▶  iPhone (Safari)
```

**Auf GitHub bleibt nichts liegen:** kein Artifact, kein Release. Der Toolchain-Zip enthält Apples SDK, der Claude-Code-Zip Anthropics Programm. Beides ist nur für dich.

## Einrichten

1. **Container starten** (Unraid/Docker):
   ```sh
   docker compose up -d --build     # Webinterface: http://<server>:8095
   ```
   Vorher `cp .env.example .env` und in `.env` `RECEIVE_TOKEN` (zum Beispiel `openssl rand -hex 32`) und optional
   `GITHUB_TOKEN` eintragen. `.env` wird von Git ignoriert, Updates sind also nur noch
   `git pull && docker compose up -d --build`.
2. **Von außen erreichbar machen** (Pangolin): eine Resource auf den Container anlegen, zum Beispiel
   `https://toolchain.deinedomain`. Willst du das Webinterface per Pangolin-SSO schützen, brauchst du für den
   Pfad `/api/receive*` eine Bypass-Regel. Den schützt der Token.
3. **GitHub-Secrets** im Repo unter *Settings › Secrets and variables › Actions*:
   - `RECEIVE_URL`: `https://toolchain.deinedomain`
   - `RECEIVE_TOKEN`: derselbe Wert wie im Container
4. **Optional `GITHUB_TOKEN`** für den Start-Knopf im Webinterface: ein Fine-grained Personal Access Token,
   nur für dieses Repo, mit dem Recht *Actions: Read and write*.

## Bauen

Im Webinterface auf **Build auf GitHub starten** tippen oder auf github.com unter *Actions › Toolchain bauen ›
Run workflow*. Das Webinterface zeigt die Schritte des Runners live und danach den Empfang. Am Ende steht der
Zip unter **Download**.

Pushes auf `mac/**` oder den Workflow starten einen **Testlauf**. Der baut alles und prüft es, lädt aber nichts hoch.

## Notlösung ohne GitHub

Unter „Notlösung“ im Webinterface kann der Container den Ordner auch selbst aus einer hochgeladenen
Xcode-.xip bauen. Das ist eine experimentelle Linux-Portierung (`app/builder.py`) mit llvm-Werkzeugen,
Homebrew-Bottles von ghcr.io, rcodesign und ld64.lld.

## Dateien

| Pfad | Zweck |
|---|---|
| `.github/workflows/build-toolchain.yml` | Build auf `xcode-27` (macOS 27, Xcode 27 wie Henge) |
| `mac/swift_check.py` | prüft wie Henges Lader, ob swift-frontend, clang und ld alle Bibliotheken finden |
| `mac/build.sh` | Schritte 1, 3, 4, 6 auf dem Runner |
| `mac/make_opt.py` | opt/ aus Homebrew, Pfade auf `@loader_path/../lib`, ad-hoc signiert |
| `mac/pack.py`, `mac/upload.py` | Zip packen, in Teilen mit SHA-256-Prüfung hochladen |
| `app/server.py` | Webinterface, Empfang, GitHub-Status |
| `app/builder.py` … | lokale Notlösung |

## Rechtliches

Das Repo enthält keine Apple-Dateien. Der erzeugte Zip enthält das iPhone-SDK, clang und Swift aus Xcode,
**nicht weitergeben**. Lizenz: GPL-2.0-or-later. Teile portieren Henge `tools/phone-kit/make_toolchain.sh`.
