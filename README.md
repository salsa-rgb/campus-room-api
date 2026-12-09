# Laporan Praktikum Modul 4 (Pertemuan ke-9) – Lab 5
## Pipeline Continuous Deployment (CD) Otomatis via SSH Deploy Keys, Mitigasi Downtime, dan Validasi Healthcheck

**Mata Kuliah:** DevOps (MK40) – S1 Teknologi Informasi, Universitas Pendidikan Nasional (UNDIKNAS)
**Studi Kasus:** Campus Room Booking & Availability API (`campus-room-api`) – Python 3.12, FastAPI, Uvicorn

---

## 1. Identitas Praktikan & Infrastruktur Target

| Komponen | Keterangan |
|---|---|
| Nama Lengkap & NIM | Salsabila Nur Shafa – 42430040 |
| Tautan Repositori GitHub | https://github.com/salsa-rgb/campus-room-api |
| Provider Server Target | Opsi 3 modul: Ubuntu 24.04 VM lokal (Canonical Multipass, driver Hyper-V) + Cloudflare Quick Tunnel (`cloudflared`) |
| URL Publik Live Server Target | https://rentals-apan-ridge-translate.trycloudflare.com/healthz (dan `/docs`, `/api/rooms`) |
| Registry Image | `ghcr.io/salsa-rgb/campus-room-api` (paket berstatus Public) |

> **Catatan URL publik.** Alamat `trycloudflare.com` pada Cloudflare Quick Tunnel dibuat acak dan **berubah setiap kali tunnel dimulai ulang**. URL di atas adalah alamat yang aktif saat laporan ini disusun. URL pada bukti SC-03 (`cottage-eco-mentioned-arrangements...`) adalah alamat tunnel yang aktif ketika rilis `v1.1.0` diuji, dan sudah tidak berlaku karena tunnel kemudian diarahkan ulang ke Nginx (port 80). Server hanya dapat diakses selama laptop dan VM menyala.

### Ringkasan Rilis

| Tag | Tujuan | Hasil pipeline |
|---|---|---|
| `v1.0.0` | Deployment otomatis pertama | Berhasil (hijau) |
| `v1.1.0` | Menambah ruangan `LAB-AI-03` tanpa membuka terminal SSH | Berhasil (hijau) |
| `v1.2.0-broken` | Simulasi rilis cacat untuk menguji Auto-Rollback | Deploy dibatalkan (merah, disengaja), produksi tetap `v1.1.0` |
| `v1.3.0` | Deployment lewat Nginx upstream swap + pruning image | Berhasil (hijau) |

---

## 2. Analisis Konseptual

### 2.1 Perbedaan Continuous Delivery vs. Continuous Deployment

Keduanya melanjutkan Continuous Integration: kode yang lolos pengujian dibangun menjadi artefak (di sini container image di GHCR). Perbedaannya ada pada **siapa yang memutuskan rilis ke produksi**.

- **Continuous Delivery** menjaga artefak selalu siap dirilis, tetapi rilis ke produksi menunggu **persetujuan manual** (manual approval gate) dari pihak berwenang, misalnya Release Manager. Siklus rilis terkendali sesuai jadwal bisnis.
- **Continuous Deployment** menghilangkan gerbang manusia. Setiap perubahan yang lolos seluruh pengujian otomatis **langsung** dirilis ke server target, sehingga siklus rilis hanya hitungan menit setelah `git push` tag.

Pemilihan strategi bergantung pada risiko:

| Aspek | Continuous Delivery | Continuous Deployment |
|---|---|---|
| Pemicu rilis | Persetujuan manual | Otomatis setelah semua uji lolos |
| Cocok untuk | Sistem teregulasi/kritis (keuangan, kesehatan), perlu audit dan jadwal rilis | Layanan dengan uji otomatis matang, rilis kecil dan sering |
| Syarat keamanan | Uji di staging dan otorisasi rilis | Uji menyeluruh, healthcheck pasca-deploy, dan Auto-Rollback |

Pada praktikum ini diterapkan **Continuous Deployment**: push tag `v*` memicu pytest, build image, SSH ke server, dan deployment tanpa intervensi terminal. Karena tidak ada manusia sebagai pengaman terakhir, pengamannya dipindahkan ke mekanisme otomatis: healthcheck `HTTP 200` dan Auto-Rollback (terbukti pada SC-04).

### 2.2 Arsitektur Keamanan SSH Deploy Key

Pipeline memakai pasangan kunci asimetris **Ed25519** yang dibuat khusus untuk satu keperluan (deployment aplikasi ini), bukan kunci pribadi pengguna dan bukan password.

- **Kunci publik** (`mk40_deploy_key.pub`) ditanam di `~/.ssh/authorized_keys` milik user **non-root** `deployer` pada server target. Kunci publik tidak rahasia, tetapi hanya menerima tantangan yang dapat dijawab oleh pemilik kunci privat.
- **Kunci privat** (`mk40_deploy_key`) disimpan terenkripsi di **GitHub Repository Secrets** (`SSH_PRIVATE_KEY`), tidak pernah di-commit (pola `mk40_deploy_key*` masuk `.gitignore`, dan kunci dibuat di luar folder repo).
- Saat job `deploy-to-cloud-vm` berjalan, runner menulis kunci privat ke berkas sementara berizin `600` di runner yang bersifat sementara, membuka sesi SSH, menjalankan siklus pembaruan, lalu runner dimusnahkan.
- Server membuktikan identitas klien lewat **tantangan tanda tangan digital**: runner menandatangani data sesi dengan kunci privat dan server memverifikasinya dengan kunci publik. Kunci privat tidak pernah dikirim melalui jaringan.

Lapisan pengamanan tambahan:

| Kontrol | Penerapan |
|---|---|
| Tanpa password | Autentikasi hanya dengan kunci, sehingga tidak rentan brute-force password |
| Prinsip hak minimum | User `deployer` non-root; hanya boleh `sudo` untuk `nginx -t` dan `nginx -s reload` (berkas `/etc/sudoers.d/deployer-nginx`) |
| Firewall | UFW aktif; hanya port 22, 80, dan 8080 yang diizinkan |
| Jalur akses | Koneksi SSH dari runner melintasi Cloudflare Tunnel (`ProxyCommand cloudflared access tcp`), jadi port SSH VM tidak dibuka langsung ke internet |
| Isolasi aplikasi | Kontainer berjalan sebagai user non-root (`appuser`) dan dipetakan ke `127.0.0.1` pada mode Nginx |

### 2.3 Analisis Mitigasi Downtime: Recreate vs. Health-Gated Swap + Nginx Reload

**Strategi Recreate** (`docker stop && docker rm` lalu `docker run`):

- Ada jeda ketika tidak ada kontainer yang melayani, yaitu selama image ditarik dan aplikasi baru start. Pengguna menerima `502 Bad Gateway` atau `Connection Refused`.
- Bila versi baru cacat saat startup, kontainer lama sudah terlanjur dihapus sehingga **layanan produksi mati total** dan pemulihan harus manual.

**Strategi Health-Gated Swap + Nginx Reload** (diimplementasikan):

1. Kontainer lama tetap melayani lalu lintas.
2. Versi baru dinyalakan sebagai **kandidat** di port cadangan (8081 atau 8082 secara bergantian) dan diuji `GET /healthz` hingga `HTTP 200`.
3. Jika gagal, kandidat dihapus dan pipeline `exit 1`; **produksi lama tidak tersentuh** (Auto-Rollback, bukti SC-04).
4. Jika sehat, upstream Nginx ditulis ulang ke port kandidat, `nginx -t` memvalidasi konfigurasi, lalu `nginx -s reload`. Reload bersifat *graceful*: worker lama menyelesaikan permintaan yang sedang berjalan sementara worker baru melayani koneksi baru.
5. Verifikasi ulang lewat Nginx (port 80); bila gagal, upstream lama dipulihkan.
6. Kontainer lama dimatikan **paling akhir**, lalu image lama dibersihkan.

| Aspek | Recreate | Health-Gated Swap + Nginx Reload |
|---|---|---|
| Jeda layanan | Ada (selama pull dan startup) | Dirancang tanpa jeda; pengalihan lewat reload graceful |
| Rilis cacat | Produksi mati total | Dibatalkan otomatis, versi lama tetap melayani |
| Pemulihan | Manual | Otomatis (rollback upstream/kandidat) |
| Kompleksitas | Rendah | Lebih tinggi (Nginx, dua port, skrip validasi) |
| Kebutuhan sumber daya | 1 kontainer | Sementara 2 kontainer saat transisi |

Catatan keterbatasan: pada satu server tunggal, strategi ini tidak melindungi dari kegagalan server atau jaringan itu sendiri, dan klaim "tanpa downtime" pada praktikum ini didasarkan pada rancangan mekanisme (kontainer lama tetap hidup sampai upstream beralih), belum diuji dengan beban lalu lintas terukur.

---

## 3. Rekapitulasi Bukti Screenshot & Logbook Pengujian

### SC-01 – Konfigurasi Cloud VM & SSH Deploy Key (Tahap 1 dan 2)

![SC-01](docs/screenshots/sc01-tahap1-vm-ssh-secrets.png)

Gambar memperlihatkan (a) `multipass list` dengan VM `campus-vm` berstatus **Running** (IP `10.97.0.166`) dan `ufw status` **active** dengan port 22, 8080, dan 80 diizinkan; (b) perintah `ssh -i ~/.ssh/mk40_deploy_key deployer@...` yang berhasil tanpa password dan menampilkan `Docker version 29.10.1` serta `deployer`; dan (c) halaman GitHub Repository Secrets yang memuat empat secret (`SSH_PRIVATE_KEY`, `VM_HOST`, `VM_PORT`, `VM_USER`) dengan nilai terenkripsi.

### SC-02 – Otomasi Rilis `v1.0.0` via GitHub Actions Runner (Tahap 3)

![SC-02](docs/screenshots/sc02-tahap3-cd-runner-logs.png)

Log job `deploy-to-cloud-vm` memperlihatkan koneksi SSH ke VM, `docker pull` image `ghcr.io/salsa-rgb/campus-room-api:v1.0.0`, validasi kandidat di port 8081 hingga `HTTP 200`, pengalihan ke port produksi, verifikasi `HTTP 200`, dan baris `[SUCCESS] Deployment selesai, versi 1.0.0 melayani HTTP 200`. Respons `000` pada beberapa percobaan awal adalah wajar karena kontainer baru masih start.

### SC-03 – Pembaruan Otomatis `v1.1.0` dan Validasi HTTP 200 (Tahap 4)

![SC-03](docs/screenshots/sc03-tahap4-live-url-v110.png)

Akses melalui URL publik (header `Server: cloudflare`) ke `/healthz` dan `/api/rooms` mengembalikan `HTTP/1.1 200 OK`, `"version":"1.1.0"`, `container_id` `0c792a27244e` (berbeda dari `v1.0.0`), `"total":4`, dan ruangan baru `LAB-AI-03` tampil di daftar. Rilis dilakukan hanya dengan `git push` tag, tanpa membuka terminal SSH server.

### SC-04 – Uji Ketahanan Auto-Rollback pada Rilis Cacat (Tahap 5)

![SC-04](docs/screenshots/sc04-tahap5-autorollback.png)

Pada run tag `v1.2.0-broken`, kandidat di port 8081 mengembalikan `HTTP 503` pada seluruh 15 percobaan sehingga muncul `[AUTO-ROLLBACK TRIGGERED] Kandidat baru gagal healthcheck (HTTP 503)!` dan `[ROLLBACK] Kontainer produksi lama tetap berjalan: ...:v1.1.0`. Job berakhir merah (`exit 1`) sesuai rancangan. Sesudahnya URL produksi tetap `HTTP/1.1 200 OK`, `"version":"1.1.0"`, dengan `container_id` yang sama (`0c792a27244e`), membuktikan kontainer lama tidak tersentuh.

### SC-05 – Nginx Upstream Swap dan Pembersihan Disk (Latihan Mandiri)

![SC-05](docs/screenshots/sc05-tahap6-zerodowntime-nginx.png)

Log runner `v1.3.0` memperlihatkan alur: upstream aktif semula port 8080, kandidat di 8081 lolos healthcheck, `nginx -t` berhasil, `nginx -s reload` berhasil, verifikasi lewat Nginx port 80 `HTTP 200`, kontainer lama `campus-room-prod` dimatikan, dan `docker image prune` dijalankan dengan daftar `docker images` dilampirkan. Pada server, `upstream.conf` berisi `server 127.0.0.1:8081;`, hanya kontainer `campus-room-8081` (`v1.3.0`) yang berjalan, dan akses lewat URL publik (yang diteruskan Nginx pada port 80) mengembalikan `HTTP 200` dengan `"version":"1.3.0"`.

> Pada rilis `v1.3.0`, `docker image prune -af --filter "until=24h"` melaporkan `Total reclaimed space: 0B`. Ini bukan kegagalan: filter `until=24h` hanya menghapus image yang berumur lebih dari 24 jam, sedangkan seluruh image dibuat pada hari yang sama. Efek pembersihan baru terlihat pada rilis-rilis berikutnya.

### Tabel Logbook Verifikasi Pengujian CD

| Kode Uji | Skenario Pengujian | Bukti Screenshot | Indikator Verifikasi | Status |
|---|---|---|---|---|
| CD-01 | Konfigurasi Cloud VM & SSH Deploy Key tanpa password | `sc01-tahap1-vm-ssh-secrets.png` | Login SSH key sukses dan 4 GitHub Secrets terenkripsi aktif | **PASS** |
| CD-02 | Otomasi rilis `v1.0.0` via GitHub Actions runner | `sc02-tahap3-cd-runner-logs.png` | Job `deploy-to-cloud-vm` hijau tanpa intervensi terminal manual | **PASS** |
| CD-03 | Pembaruan otomatis rilis `v1.1.0` dan validasi HTTP 200 | `sc03-tahap4-live-url-v110.png` | Endpoint publik mengembalikan HTTP 200 OK dengan `version: 1.1.0` dan `LAB-AI-03` | **PASS** |
| CD-04 | Uji ketahanan Auto-Rollback pada rilis cacat | `sc04-tahap5-autorollback.png` | Kandidat gagal dibatalkan; versi produksi 1.1.0 tetap HTTP 200 | **PASS** |
| CD-05 | Nginx upstream swap dan pruning disk | `sc05-tahap6-zerodowntime-nginx.png` | Akses port 80 lancar lewat Nginx, `nginx -s reload` dan `docker image prune` berjalan di runner | **PASS** |

---

## 4. Rincian Implementasi

### Struktur Repositori

```
campus-room-api/
├── .github/workflows/cd.yml     # Pipeline CI/CD (test, build, deploy)
├── app/main.py                  # FastAPI: /, /healthz, /api/rooms, /api/bookings
├── tests/test_main.py           # Uji otomatis pytest
├── scripts/setup-nginx.sh       # Penyiapan Nginx pada server target
├── docs/screenshots/            # Bukti SC-01 s.d. SC-05
├── Dockerfile                   # Multi-stage, python:3.12-slim, user non-root
└── requirements.txt
```

### Alur Pipeline (`cd.yml`)

1. **`build-and-publish`** (setiap push `main` dan tag `v*`): checkout, setup Python 3.12, `pytest -v`, login GHCR, ekstraksi tag versi, build dan push image.
2. **`deploy-to-cloud-vm`** (hanya untuk tag `v*`, dengan `concurrency` agar dua deployment tidak berebut): pasang `cloudflared`, tulis kunci SSH dari Secrets, lalu eksekusi skrip jarak jauh: pull image, kandidat, healthcheck, alihkan upstream Nginx, verifikasi, bersihkan kontainer dan image lama.

### Penyesuaian terhadap Modul

| Hal | Penyesuaian | Alasan |
|---|---|---|
| Server target | VM lokal (Multipass) dan Cloudflare Tunnel, bukan VPS ber-IP publik | Opsi 3 modul (tanpa kartu kredit/akun cloud berbayar) |
| Koneksi SSH | Lewat `ProxyCommand cloudflared access tcp`; `VM_HOST` berisi hostname tunnel | VM berada di belakang NAT jaringan lokal |
| Pemicu deploy | Hanya tag `v*`, push `main` hanya test dan build | Mencegah dua deployment bersamaan saat `main` dan tag didorong berurutan |
| Simulasi rilis cacat | Nama tag mengandung `broken` menyalakan kandidat dengan `SIMULATE_BROKEN_RELEASE=true` | Tidak perlu mengubah `main.py` sementara; hasil sama dengan skenario modul |
| Berkas `main.py` | Endpoint `/api/rooms` dan `/api/bookings` dilengkapi | Potongan kode pada modul terhenti sebelum fungsi endpoint |
| `cd.yml` | Job `deploy-to-cloud-vm` dan langkah build/push image ditulis lengkap | Berkas pada modul hanya memuat job pertama |

### Menjalankan Uji Lokal

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest -v
docker build -t campus-room-api:test .
docker run --rm -p 8080:8080 campus-room-api:test
```

### Cara Merilis

```bash
git tag -a vX.Y.Z -m "Release vX.Y.Z"
git push origin vX.Y.Z
```

Setelah tag didorong, pipeline berjalan otomatis; hasilnya dapat dipantau pada tab **Actions** dan diverifikasi lewat `GET /healthz`.

---

## 5. Kesimpulan

Pipeline Continuous Deployment berhasil dibangun end-to-end: dari `git push` tag, pengujian otomatis, build dan publikasi image ke GHCR, hingga deployment ke server target melalui SSH Deploy Key Ed25519 dengan user non-root, tanpa intervensi terminal manual. Strategi Health-Gated Swap terbukti melindungi produksi dari rilis cacat melalui Auto-Rollback (`v1.2.0-broken`), dan penambahan Nginx upstream swap serta pruning image melengkapi mitigasi downtime dan efisiensi disk. Kelima pengujian pada logbook (CD-01 s.d. CD-05) berstatus **PASS**.