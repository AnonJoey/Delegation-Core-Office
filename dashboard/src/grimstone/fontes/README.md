# Fonts of the Observatory

The Observatory is drawn in the Grimstone identity: Saira for titles, IBM Plex Sans for text and IBM Plex Mono
for data. The page never asks the network for anything, so until these files were bundled only people who
already had the three families installed saw the identity; everyone else got the system font.

| File | Family | Weight | Subset | Bytes |
|---|---|---|---|---|
| `ibm-plex-mono-400-latin-ext.woff2` | IBM Plex Mono | 400 | latin-ext | 13,356 |
| `ibm-plex-mono-400-latin.woff2` | IBM Plex Mono | 400 | latin | 14,648 |
| `ibm-plex-mono-500-latin-ext.woff2` | IBM Plex Mono | 500 | latin-ext | 13,400 |
| `ibm-plex-mono-500-latin.woff2` | IBM Plex Mono | 500 | latin | 14,904 |
| `ibm-plex-sans-variavel-latin-ext.woff2` | IBM Plex Sans | 400 to 600 (variable) | latin-ext | 30,964 |
| `ibm-plex-sans-variavel-latin.woff2` | IBM Plex Sans | 400 to 600 (variable) | latin | 45,712 |
| `saira-variavel-latin-ext.woff2` | Saira | 100 to 900, width 50% to 125% (variable) | latin-ext | 67,188 |
| `saira-variavel-latin.woff2` | Saira | 100 to 900, width 50% to 125% (variable) | latin | 98,912 |

Total: 299,084 bytes. Upright style only; the page has no italic of its own, and the browser slants the text
of a note when it needs to.

## Where they come from

Google Fonts (CSS API v2), release `v23` of each family, downloaded on 2026-11-28 and stored unmodified.
`SHA256SUMS` holds the checksum of every file. `fontes.css` is the stylesheet the page loads: the same
`@font-face` rules Google serves, with the address of each file replaced by its name in this folder.

## License

Both families are under the SIL Open Font License 1.1: `OFL-Saira.txt` (The Saira Project Authors) and
`OFL-IBM-Plex.txt` (IBM Corp., Reserved Font Name "Plex"). That license covers the font files in this folder
and nothing else in the repository.
