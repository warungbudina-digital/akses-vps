# Audit Implementasi Nyata Voicebox via Google Colab GPU

> Audit dilakukan 2026-12-20, via browser automation `gui61-live` (lihat memori
> `project_61_gui_vault`), terhadap repo **`github.com/clawapp810-netizen/voicebox`**
> (lihat memori `project_voicebox_hosting_eval` untuk konteks lengkap proyek).
> Tujuan: membuktikan backend TTS Voicebox benar-benar menghasilkan audio nyata di
> GPU, bukan sekadar membaca kode/README.

---

## 0. Ringkasan eksekutif

| Pertanyaan | Jawaban |
|---|---|
| Apakah backend Voicebox (engine Kokoro) benar-benar menghasilkan audio nyata? | **YA, terverifikasi** — 244.844 byte, 24000Hz, 5,10 detik, RMS energi 0,10000, waveform jelas berbentuk ucapan |
| Apakah notebook publik (`colab_audit.ipynb`) sudah bersih dijalankan siapa pun? | **YA**, setelah 5 bug ditemukan+difix (lihat §2) |
| Kenapa runtime Colab sempat terputus di tengah audit? | Idle timeout Colab — lihat mekanisme di §1 |
| Apakah runtime bisa dijaga tetap hidup? | **YA**, cell keep-alive (ping loop) — lihat §3 |

**Link notebook:** `https://githubtocolab.com/clawapp810-netizen/voicebox/blob/main/colab_audit.ipynb`

---

## 1. Mekanisme disconnect Colab (dipetakan dari observasi langsung, bukan dugaan)

Google Colab (tier gratis) punya dua limit independen:

1. **Idle timeout** (~90 menit) — dipicu kalau **tidak ada *cell* yang sedang aktif
   *running*** di frontend. Ini kuncinya: yang dicek adalah status "busy" cell,
   **BUKAN** apakah ada proses yang masih hidup di background VM.
2. **Batas umur VM maksimum** (~12 jam) — hard limit, berlaku walau aktif terus.

Masalahnya ada di pola arsitektur notebook semacam ini: cell yang men-start server
lewat `subprocess.Popen(...)` lalu **cell itu sendiri selesai** begitu `/health`
menjawab 200. Dari titik itu, Colab melihat notebook "diam" — walau proses server
masih hidup diam-diam di background. Kalau tidak ada cell baru yang dijalankan /
tidak ada interaksi UI, jam idle berjalan tanpa tertahan sampai akhirnya **seluruh
VM (termasuk proses anak di background) ditutup paksa**.

**Bukti konkret** (screenshot sesi ini): setelah runtime disconnect, counter eksekusi
cell yang tadinya `[2] ✓` berubah balik jadi tombol ▶ kosong, dan gauge RAM/Disk di
toolbar kosong total — tanda pasti kernel sudah di-reset.

---

## 2. Lima bug ditemukan + difix di `colab_audit.ipynb` (bukan bug Voicebox)

Catatan penting: kelima bug ini adalah bug di **notebook audit** yang ditulis untuk
sesi ini, bukan cacat di backend Voicebox itu sendiri.

| # | Bug | Gejala | Fix |
|---|---|---|---|
| 1 | `git clone` tanpa `-b main` | Diam-diam checkout branch default repo (`0.6-dictation-fixes`, bukan `main`) → `requirements-nodeps.txt` 404 + env tak cocok | `git clone -b main` eksplisit + `assert` branch yang ter-checkout |
| 2 | Python 3.13 (default Colab) vs `kokoro>=0.9.4` (`Requires-Python <3.13,>=3.10`) | `pip install -r requirements.txt` gagal SENYAP (`!pip install` tak melempar exception) → `ModuleNotFoundError: fastmcp` 10+ menit kemudian, membingungkan | venv Python 3.12 terpisah via `uv` (`uv python install 3.12`), semua `pip install` lewat venv itu + `check=True` |
| 3 | `/generate/{id}/status` diasumsikan JSON biasa | Endpoint ini **SSE** (`StreamingResponse`, `media_type="text/event-stream"`) → `requests.get(...).json()` selalu `JSONDecodeError: Expecting value: line 1 column 1` | Konsumsi via `requests.get(..., stream=True)` + `iter_lines()` + parse prefix `data:` |
| 4 | `ping` binary tidak ada di image dasar Colab | Cell keep-alive (§3) crash `FileNotFoundError: No such file or directory: 'ping'` | Tambah `iputils-ping` ke apt-deps + cell jadi defensif (auto-`apt-get install` on-the-fly + fallback TCP-connect socket test) |
| 5 | Reopen tab + "Jalankan semua" tanpa eksplisit disconnect runtime dulu | Reuse runtime basi (GPU `nvidia-smi` masih nunjukkan proses lama 752MiB) → `git clone` gagal `exit status 128` | WAJIB eksplisit **Runtime → "Putuskan koneksi dan hapus runtime" → Ya** sebelum re-run, bukan cukup tutup+buka tab baru |

Bug #3 sempat dicurigai sebagai crash backend Voicebox (reproduksi 2× dengan
`gen_id` berbeda, error sama persis). Verifikasi sebelum menyimpulkan: baca
langsung source `backend/routes/generations.py` — konfirmasi endpoint itu memang
SSE, bukan bug backend. **Pelajaran:** `JSONDecodeError` di karakter pertama bisa
berarti badan response kosong ATAU format non-JSON yang sebenarnya valid (SSE,
HTML, plain-text) — jangan simpulkan "crash" tanpa baca source endpoint-nya dulu.

---

## 3. Cell keep-alive (ping loop) — menjaga runtime tetap hidup

Cell baru ("9. Jaga runtime tetap hidup") ditambahkan ke notebook: `while True`
tanpa henti, `ping 8.8.8.8` + cek `/health` backend tiap 60 detik, print timestamp
tiap iterasi. Karena ada cell yang selalu berstatus "busy", Colab tidak lagi
menganggap notebook idle.

```python
def ping_8888():
    """ping -c1 8.8.8.8 kalau ada; fallback TCP connect test (DNS port 53) kalau tetap tak ada."""
    if shutil.which("ping") is not None:
        r = subprocess.run(["ping", "-c", "1", "-W", "3", "8.8.8.8"], capture_output=True, text=True)
        return r.returncode == 0
    try:
        with socket.create_connection(("8.8.8.8", 53), timeout=3):
            return True
    except OSError:
        return False
```

Stop manual via menu **Runtime → Interrupt execution** kalau audit sudah selesai,
baru lanjut ke cell "10. (Opsional) Matikan server" untuk mematikan backend dengan
rapi.

**Terverifikasi live:** 9+ iterasi berturut-turut tanpa error
(`internet: OK | backend Voicebox: OK` tiap 60 detik).

---

## 4. Hasil audit final (terverifikasi, bukan diasumsikan)

Setelah seluruh fix, dijalankan ulang dari VM yang benar-benar baru (clone → apt →
venv Python 3.12 → backend sehat → voice profile → `/speak` + poll SSE → unduh &
verifikasi audio), semua cell hijau tanpa satu pun intervensi manual:

- GPU: Tesla T4 terdeteksi (`gpu_available: True, gpu_type: 'CUDA (Tesla T4)'`)
- Preset voice Kokoro: 54 voice ter-listing dari server hidup
- Audio hasil generate: **244.844 byte, sample rate 24000Hz, durasi 5,10 detik,
  RMS energi 0,10000** (ambang silent 0,001 — jauh di atasnya)
- Waveform plot: pola ucapan jelas, bukan noise/flat
- Hasil **reproducible** — run kedua (setelah fix bug #4/#5) menghasilkan angka
  byte-identik dengan run pertama

**Kesimpulan: backend Voicebox TTS (engine Kokoro) benar-benar berfungsi dan
menghasilkan audio nyata**, bukan placeholder/mock — terbukti jalan nyata di GPU
Colab gratis.

---

## 5. Commit history notebook (`colab_audit.ipynb`, branch `main`)

| Commit | Perubahan |
|---|---|
| `a3481a5` | Notebook awal (clone tanpa branch, pip biasa, health-poll 6 menit buta) |
| `8e984d1a` | Fix branch eksplisit `main` + venv Python 3.12 via `uv` + health-poll gagal cepat |
| `91c5212f` | Fix cell 7: `/generate/{id}/status` dikonsumsi sbg SSE (bukan JSON biasa) |
| `b99580c2` | Tambah cell 9 keep-alive (ping loop) |
| `d26ed494` | Fix cell 9: pasang `iputils-ping` kalau belum ada + fallback socket-check |

---

## 6. Catatan automation (gotcha baru, dicatat utk referensi masa depan)

- Tombol Colab (Connect, Jalankan semua, dialog konfirmasi) adalah **custom
  element shadow-DOM** (`colab-connect-button`, `colab-notebook-toolbar-run-button`,
  `md-filled-button`, dst.) — perlu selector shadow-piercing (`tag >> button`) atau
  JS `elementFromPoint(x,y)` + `.click()` langsung; selector teks biasa sering
  timeout.
- **Monaco editor (dipakai Colab utk sel kode) tidak bisa diketik lewat locator
  Playwright biasa** — textarea asli selalu ketiban `view-line` overlay
  (`subtree intercepts pointer events`). Workaround yang terbukti: edit `.ipynb`
  di luar Colab (lokal) → upload ulang ke GitHub → reload tab. **Belum
  terpecahkan** utk mengetik kode baru langsung di sesi Colab yang sedang hidup.
- Panel **Terminal** bawaan Colab ternyata jalan di DOM/iframe terpisah dari
  notebook utama — `evaluate` JS yang berhasil menjangkau shadow-DOM tombol
  run-cell **tidak bisa** menjangkau textarea di dalamnya. Tidak jadi jalan pintas
  utk masalah Monaco di atas.
- Scroll notebook harus lewat `colab-scroller.notebook-container` (set `scrollTop`
  langsung via JS) — `window.scrollBy()` tidak berefek, dan `PageDown`/`PageUp`
  via keyboard gagal kalau sebuah sel Monaco masih dalam mode edit (harus
  `Escape` dulu).
