import json
import os
from datetime import datetime
from PIL import Image
import streamlit as st
from google import genai
from google.genai import types
import gspread

# === PENGATURAN ===
NAMA_TAB = "LOGSHEET DESEMBER"
PETA_BAY = {
    "ARJAWINANGUN 1": ("C", "F", "G"),
    "PARAKAN 2":      ("R", "U", "V"),
    "TRAFO 1":        ("Y", "AB", "AC"),
    "TRAFO 2":        ("AH", "AK", "AL"),
    "TRAFO 3":        ("AQ", "AT", "AU"),
}
URUTAN_JAM = {"10": 0, "14": 1, "19": 2}

st.set_page_config(page_title="Logsheet Gardu Induk", page_icon="⚡", layout="centered")


def ambil_konfigurasi():
    """Membaca API Key, URL Sheet, dan kredensial dari Streamlit Secrets (cloud) atau file lokal (laptop)."""
    try:
        api_key = st.secrets["GEMINI_API_KEY"]
        url_sheet = st.secrets["URL_SHEET"]
        kredensial = dict(st.secrets["gcp_service_account"])
        gc = gspread.service_account_from_dict(kredensial)
    except Exception:
        api_key = os.environ.get("GEMINI_API_KEY", "")
        url_sheet = os.environ.get("URL_SHEET_COBA", "https://docs.google.com/spreadsheets/d/1QB51xaZrNrOonu0Z4cNwsISpxzP39Uuda4DTOionMy8/edit?gid=2062177227#gid=2062177227")
        gc = gspread.service_account(filename="credentials.json")
    return api_key, url_sheet, gc

def ke_float(nilai):
    if nilai is None:
        return None
    if isinstance(nilai, (int, float)):
        return float(nilai)
    try:
        return float(str(nilai).strip().replace(",", ".").split()[0])
    except (ValueError, IndexError):
        return None


def baca_foto_ion(client_ai, gambar):
    prompt = """
    Kamu adalah asisten operator gardu induk.
    Foto ini adalah layar LCD hijau meter listrik Schneider PowerLogic ION8650.
    Terdapat 3 kemungkinan tampilan layar:
    1) Layar tegangan 3 baris ("kV RS", "kV ST", "kV TR", nilai sekitar 18-24): isi kv_rs, kv_st, kv_tr.
    2) Layar tegangan 4 baris ("VLL", "VLN-R", "VLN-S", "VLN-T"): isi vll dengan angka di samping VLL.
    3) Layar daya 2 baris (baris pertama berlabel "MW" dan baris kedua berlabel "MVAR", angka di sisi kanan): isi daya_mw dan daya_mvar.

    Abaikan tanggal/jam dan tulisan kecil di baris paling bawah layar LCD.
    Kembalikan HANYA objek JSON berisi angka murni (pakai titik desimal, sertakan minus jika negatif, atau null jika tidak ada di layar):
    {"vll": null, "kv_rs": null, "kv_st": null, "kv_tr": null, "daya_mw": null, "daya_mvar": null}
    """
    respons = client_ai.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[prompt, gambar],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    mentah = json.loads(respons.text)

    vll = ke_float(mentah.get("vll"))
    if vll is not None:
        tegangan_kv = round(vll, 2)
    else:
        tiga_fasa = [ke_float(mentah.get(k)) for k in ("kv_rs", "kv_st", "kv_tr")]
        valid = [x for x in tiga_fasa if x is not None]
        tegangan_kv = round(sum(valid) / len(valid), 2) if valid else None

    return {
        "tegangan_kv": tegangan_kv,
        "daya_mw": ke_float(mentah.get("daya_mw")),
        "daya_mvar": ke_float(mentah.get("daya_mvar")),
    }


def baca_foto_hmi(client_ai, gambar):
    prompt = """
    Kamu adalah asisten operator gardu induk.
    Periksa apakah foto ini adalah layar monitor HMI Single Line Diagram berwarna gelap yang memiliki diagram busbar dan label teks bay.
    Jika foto ini BUKAN layar HMI (misalnya foto meter fisik LCD hijau Schneider ION8650), kembalikan JSON kosong {}.

    Jika benar layar HMI, cari bay berikut berdasarkan labelnya lalu baca nilai kV, MW, dan MVar di samping masing-masing bay:
    - Label "ARJWN-1" atau "=E03" -> kunci "ARJAWINANGUN 1"
    - Label "PRKAN-2" atau "=E09" -> kunci "PARAKAN 2"

    Aturan:
    1. Ubah koma desimal (misal 68,83 atau -5,37) menjadi angka titik (68.83 atau -5.37).
    2. Sertakan tanda minus (-) jika angkanya negatif.
    3. HANYA masukkan bay yang labelnya benar-benar terlihat di layar.

    Kembalikan HANYA objek JSON dengan struktur persis seperti format berikut:
    {
      "ARJAWINANGUN 1": {"tegangan_kv": 0.0, "daya_mw": 0.0, "daya_mvar": 0.0},
      "PARAKAN 2": {"tegangan_kv": 0.0, "daya_mw": 0.0, "daya_mvar": 0.0}
    }
    """
    respons = client_ai.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[prompt, gambar],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    mentah = json.loads(respons.text)

    hasil = {}
    for nama_bay, nilai in mentah.items():
        if nama_bay in PETA_BAY and isinstance(nilai, dict):
            kv = ke_float(nilai.get("tegangan_kv"))
            mw = ke_float(nilai.get("daya_mw"))
            mvar = ke_float(nilai.get("daya_mvar"))
            if any(v is not None for v in (kv, mw, mvar)):
                hasil[nama_bay] = {
                    "tegangan_kv": kv,
                    "daya_mw": mw,
                    "daya_mvar": mvar,
                }
    return hasil


def gabungkan_data(nama_bay, data_baru):
    if nama_bay not in st.session_state.hasil_bay:
        st.session_state.hasil_bay[nama_bay] = {
            "tegangan_kv": None,
            "daya_mw": None,
            "daya_mvar": None,
        }
    for k in ("tegangan_kv", "daya_mw", "daya_mvar"):
        if data_baru.get(k) is not None:
            st.session_state.hasil_bay[nama_bay][k] = data_baru[k]


def kirim_ke_sheets(gc, url_sheet, hasil_bay, tanggal, jam):
    worksheet = gc.open_by_url(url_sheet).worksheet(NAMA_TAB)
    baris = 8 + (tanggal - 1) * 3 + URUTAN_JAM[jam]

    paket_update = []
    for nama_bay, data in hasil_bay.items():
        kol_kv, kol_mw, kol_mvar = PETA_BAY[nama_bay]
        if data.get("tegangan_kv") is not None:
            paket_update.append({"range": f"{kol_kv}{baris}", "values": [[float(data["tegangan_kv"])]]})
        if data.get("daya_mw") is not None:
            paket_update.append({"range": f"{kol_mw}{baris}", "values": [[float(data["daya_mw"])]]})
        if data.get("daya_mvar") is not None:
            paket_update.append({"range": f"{kol_mvar}{baris}", "values": [[float(data["daya_mvar"])]]})

    worksheet.batch_update(paket_update, value_input_option="RAW")
    return baris, len(hasil_bay)


# === TAMPILAN APLIKASI ===
if "hasil_bay" not in st.session_state:
    st.session_state.hasil_bay = {}

st.title("Logsheet Gardu Induk")
st.caption("Foto layar HMI atau meter ION Trafo untuk mengisi tab LOGSHEET DESEMBER.")

col1, col2 = st.columns(2)
with col1:
    tanggal = st.number_input("Tanggal", min_value=1, max_value=31, value=datetime.now().day)
with col2:
    jam = st.selectbox("Jam Catat", options=["10", "14", "19"])

st.subheader("1. Ambil atau Pilih Foto")
target = st.selectbox(
    "Jenis Foto",
    options=[
        "Layar HMI (Otomatis Arjawinangun 1 & Parakan 2)",
        "TRAFO 1",
        "TRAFO 2",
        "TRAFO 3",
    ],
)

sumber = st.radio("Sumber gambar", ["Kamera HP", "Galeri / File"], horizontal=True)
if sumber == "Kamera HP":
    foto_input = st.camera_input("Arahkan kamera ke layar meter / HMI")
else:
    foto_input = st.file_uploader("Unggah foto meter", type=["jpg", "jpeg", "png"])

if foto_input is not None and st.button("Baca Foto dengan AI", type="primary", use_container_width=True):
    try:
        api_key, _, _ = ambil_konfigurasi()
        client_ai = genai.Client(api_key=api_key)
        gambar = Image.open(foto_input)

        with st.spinner("Sedang membaca angka meter..."):
            if target.startswith("Layar HMI"):
                hasil_hmi = baca_foto_hmi(client_ai, gambar)
                if not hasil_hmi:
                    st.warning("Tidak ada bay HMI yang terbaca. Pastikan foto adalah layar HMI atau pilih TRAFO 1/2/3.")
                else:
                    for nama_bay, nilai in hasil_hmi.items():
                        gabungkan_data(nama_bay, nilai)
                    st.success(f"Berhasil membaca {len(hasil_hmi)} bay dari layar HMI!")
            else:
                data_ion = baca_foto_ion(client_ai, gambar)
                gabungkan_data(target, data_ion)
                st.success(f"Data {target} berhasil ditambahkan!")
    except Exception as e:
        st.error(f"Gagal membaca foto: {e}")

st.subheader("2. Periksa & Simpan ke Google Sheets")
if not st.session_state.hasil_bay:
    st.info("Belum ada data yang terbaca. Silakan baca 1 foto dulu.")
else:
    for nama_bay in list(st.session_state.hasil_bay.keys()):
        d = st.session_state.hasil_bay[nama_bay]
        st.markdown(f"**{nama_bay}**")
        c1, c2, c3 = st.columns(3)
        kv_baru = c1.text_input("kV", value="" if d["tegangan_kv"] is None else str(d["tegangan_kv"]), key=f"{nama_bay}_kv")
        mw_baru = c2.text_input("MW", value="" if d["daya_mw"] is None else str(d["daya_mw"]), key=f"{nama_bay}_mw")
        mvar_baru = c3.text_input("MVAR", value="" if d["daya_mvar"] is None else str(d["daya_mvar"]), key=f"{nama_bay}_mvar")
        st.session_state.hasil_bay[nama_bay] = {
            "tegangan_kv": ke_float(kv_baru) if kv_baru.strip() else None,
            "daya_mw": ke_float(mw_baru) if mw_baru.strip() else None,
            "daya_mvar": ke_float(mvar_baru) if mvar_baru.strip() else None,
        }

    col_simpan, col_reset = st.columns(2)
    with col_simpan:
        if st.button("Simpan ke Sheets", type="primary", use_container_width=True):
            try:
                _, url_sheet, gc = ambil_konfigurasi()
                baris, jumlah = kirim_ke_sheets(gc, url_sheet, st.session_state.hasil_bay, int(tanggal), jam)
                st.success(f"Tersimpan! {jumlah} bay masuk ke baris {baris} (Tgl {tanggal}, Jam {jam}).")
                st.session_state.hasil_bay = {}
            except Exception as e:
                st.error(f"Gagal menyimpan: {e}")
    with col_reset:
        if st.button("Hapus Daftar", use_container_width=True):
            st.session_state.hasil_bay = {}
            st.rerun()