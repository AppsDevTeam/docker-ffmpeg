# docker-ffmpeg

## appsdevteam/ffmpeg

Převod videa jako služba vedle aplikace (sidecar), platformy `linux/amd64` a `linux/arm64`: Alpine, ffmpeg z jeho
balíčků a malý HTTP server (`server.py`, jen standardní knihovna Pythonu).

Video nahrané uživatelem je cizí soubor a ffmpeg velký parser. Ve vlastním kontejneru nevidí data ani hesla aplikace,
aplikace nemusí mít povolené spouštění procesů a převod jí nebere paměť.

### Rozhraní

`POST /convert?output=webm|mp4|image` - tělo je video, odpověď hotový soubor.

| Parametr | Výchozí | |
|---|---|---|
| `output` | povinný | `webm` (VP9), `mp4` (H.264), `image` (snímek ve WebP); vždy bez zvuku a metadat, nejvýš 30 fps |
| `width`, `height` | 1920, 1080 | největší rozměr, poměr stran se drží, menší video se nezvětšuje |
| `at` | 0 | sekunda, od které se čte (snímek); za koncem videa platí začátek |

| Stav | Význam |
|---|---|
| 200 | hotovo |
| 400 | špatný parametr, chybí tělo nebo je větší než `MAX_INPUT_MB` |
| 422 | soubor nejde převést, opakovat nemá smysl |
| 503 | převod ukončil systém (došla paměť), jde zopakovat |

`GET /health` vrací 200. Chyby jsou JSON `{"error": "..."}`. Převádí se po jednom, další požadavky čekají; když se
volající odpojí, převod se ukončí. Převod trvá i minuty - volat z fronty, ne z webového požadavku.

### Nastavení

`PORT` (8080), `MAX_INPUT_MB` (1024), `TIMEOUT` (1800 s na převod), `THREADS` (4), `WORK_DIR` (`/work`).

### Compose

```yaml
  video:
    image: appsdevteam/ffmpeg:9.1-1-20261228
    networks: [video]
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    tmpfs: [/tmp]
    volumes: [./video-work:/work]
    mem_limit: 2g
    memswap_limit: 2g
    cpus: 2

networks:
  video:
    internal: true
```

Síť `internal` jen s aplikací, která převody volá: služba nemá přihlášení a internet nepotřebuje. `/work` patří na
disk (vstup a výsledek), adresář musí být zapisovatelný pro uživatele kontejneru (10001). 4K video potřebuje 2 GB, na
1 GB převod končí nedostatkem paměti.

## Vydání

Tagy `<verze ffmpegu>-<revize>-<YYYYMMDD>` (nepřepisuje se, druhé vydání téhož dne má `-2`, projekty pinují tenhle), `<verze>-<revize>` a `<minor>`
(plovoucí). Revize se zvyšuje při změně, která může rozbít volající.

Verzi ffmpegu určuje Alpine (`ALPINE_VERSION` ve workflow). Denní běh (05:00 UTC) vydá nový image jen při změně
balíčků, push do `main` a ruční spuštění s `force` vždy. Před vydáním workflow image spustí a převede zkušební video
(`test.sh`). Potřebuje secrets `DOCKERHUB_USERNAME` a `DOCKERHUB_TOKEN`.
