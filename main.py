import threading
import time
from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from jnius import autoclass

BluetoothAdapter = autoclass("android.bluetooth.BluetoothAdapter")
UUID = autoclass("java.util.UUID")

SPP_UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
DEVICE_NAME = "OBDII"

BASE_CMDS = ["ATDP", "0100"]

PIDS_18DAF107 = [
    "22F190",
    "22F187",
    "2101",
    "2102",
    "2103",
    "2104",
    "2105",
    "2106",
    "2107",
    "2108",
    "220101",
    "220102",
    "220103",
    "220104",
    "220105",
    "220106",
    "220107",
    "220108",
    "220109",
    "22010A",
    "224801",
    "224802",
    "224901",
    "224902",
    "22D001",
    "22D101",
]

EXTRA_HEADERS_29B = [
    "18DAF110",
    "18DAF111",
    "18DAF112",
    "18DAF114",
    "18DAF158",
    "18DAF1D2",
    "18DAF1E0",
    "18DAF1E2",
]
EXTRA_HEADERS_11B = ["7E4", "7E2", "7EB"]
EXTRA_PIDS = ["220101", "224901", "2101"]


class OBDMonitorXNVApp(App):
    def build(self):
        root = BoxLayout(orientation="vertical", padding=24, spacing=12)

        self.status_label = Label(
            text="Статус: Ожидание",
            font_size="18sp",
            size_hint_y=None,
            height="36dp",
        )
        self.soc_label = Label(
            text="SoC (Заряд): -- %",
            font_size="24sp",
            bold=True,
            size_hint_y=None,
            height="40dp",
        )
        self.soh_label = Label(
            text="SOH (Здоровье): -- %",
            font_size="20sp",
            size_hint_y=None,
            height="34dp",
        )
        self.temp_label = Label(
            text="Температура батареи: -- °C",
            font_size="22sp",
            size_hint_y=None,
            height="36dp",
        )
        self.volt_label = Label(
            text="12В АКБ: -- В",
            font_size="18sp",
            size_hint_y=None,
            height="32dp",
        )

        self.log_label = Label(
            text="Лог ответов появится здесь...",
            font_size="13sp",
            halign="left",
            valign="top",
            size_hint_y=None,
        )
        self.log_label.bind(
            width=lambda *x: setattr(self.log_label, "text_size", (self.log_label.width, None)),
            texture_size=lambda *x: setattr(self.log_label, "height", self.log_label.texture_size[1] + 20),
        )

        scroll = ScrollView(size_hint=(1, 1))
        scroll.add_widget(self.log_label)

        self.btn = Button(
            text="Сканировать X-NV",
            size_hint=(1, None),
            height="64dp",
            font_size="20sp",
        )
        self.btn.bind(on_press=self.start_read_thread)

        root.add_widget(self.status_label)
        root.add_widget(self.soc_label)
        root.add_widget(self.soh_label)
        root.add_widget(self.temp_label)
        root.add_widget(self.volt_label)
        root.add_widget(scroll)
        root.add_widget(self.btn)
        return root

    def set_status(self, text):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", text))

    def set_log(self, text):
        Clock.schedule_once(lambda dt: setattr(self.log_label, "text", text))

    def set_btn_disabled(self, disabled):
        Clock.schedule_once(lambda dt: setattr(self.btn, "disabled", disabled))

    def update_readings(self, soc=None, soh=None, temp=None, volt=None):
        def _apply(dt):
            if soc is not None:
                self.soc_label.text = f"SoC (Заряд): {soc} %"
            if soh is not None:
                self.soh_label.text = f"SOH (Здоровье): {soh} %"
            if temp is not None:
                self.temp_label.text = f"Температура батареи: {temp} °C"
            if volt is not None:
                self.volt_label.text = f"12В АКБ: {volt} В"

        Clock.schedule_once(_apply)

    def drain_input(self, in_stream):
        while in_stream.available() > 0:
            if in_stream.read() == -1:
                break

    def send_cmd(self, out_stream, in_stream, cmd, timeout=0.8):
        self.drain_input(in_stream)
        out_stream.write((cmd + "\r").encode("utf-8"))
        out_stream.flush()

        deadline = time.time() + timeout
        buf = bytearray()

        while time.time() < deadline:
            while in_stream.available() > 0:
                b = in_stream.read()
                if b != -1:
                    buf.append(b)
            text = buf.decode("utf-8", errors="ignore")
            if ">" in text:
                break
            time.sleep(0.03)

        cleaned = (
            buf.decode("utf-8", errors="ignore")
            .replace(">", "")
            .replace("\r", " ")
            .replace("\n", " ")
        )
        return " ".join(cleaned.split())

    def parse_voltage_12v(self, raw):
        digits = "".join(ch for ch in raw if ch.isdigit() or ch == ".")
        try:
            val = float(digits)
            if 5.0 <= val <= 20.0:
                return f"{val:.1f}"
        except ValueError:
            pass
        return None

    def start_read_thread(self, instance):
        self.set_btn_disabled(True)
        threading.Thread(target=self.read_obd_data, daemon=True).start()

    def probe_pids(self, out_stream, in_stream, hdr, pids, log_lines, open_session=False):
        self.set_status(f"Статус: {hdr}")
        self.send_cmd(out_stream, in_stream, f"ATSH {hdr}", timeout=0.6)
        if open_session:
            s_resp = self.send_cmd(out_stream, in_stream, "1003", timeout=0.75)
            if s_resp and "NO DATA" not in s_resp and "ERROR" not in s_resp and "?" not in s_resp:
                log_lines.append(f"[{hdr}] 1003 -> {s_resp}")
                self.set_log("\n".join(log_lines[-60:]))

        for pid in pids:
            resp = self.send_cmd(out_stream, in_stream, pid, timeout=0.75)
            if resp and "NO DATA" not in resp and "ERROR" not in resp and "?" not in resp:
                log_lines.append(f"[{hdr}] {pid} -> {resp}")
                self.set_log("\n".join(log_lines[-60:]))

    def read_obd_data(self):
        socket = None
        log_lines = []
        try:
            self.set_status("Статус: Подключение к ELM327...")
            adapter = BluetoothAdapter.getDefaultAdapter()
            if not adapter or not adapter.isEnabled():
                self.set_status("Ошибка: Включите Bluetooth")
                return

            target_device = None
            bonded = adapter.getBondedDevices()
            if bonded is not None:
                for device in bonded.toArray():
                    name = device.getName()
                    if name and (
                        DEVICE_NAME in name
                        or "ELM" in name.upper()
                        or "VGATE" in name.upper()
                        or "OBD" in name.upper()
                    ):
                        target_device = device
                        break

            if not target_device:
                self.set_status("Ошибка: адаптер не в сопряжённых")
                return

            socket = target_device.createRfcommSocketToServiceRecord(SPP_UUID)
            socket.connect()

            out_stream = socket.getOutputStream()
            in_stream = socket.getInputStream()

            self.set_status("Статус: Инициализация ELM327...")
            atz = self.send_cmd(out_stream, in_stream, "ATZ", timeout=1.6)
            self.send_cmd(out_stream, in_stream, "ATE0", timeout=0.6)
            self.send_cmd(out_stream, in_stream, "ATL0", timeout=0.6)
            self.send_cmd(out_stream, in_stream, "ATS1", timeout=0.6)
            self.send_cmd(out_stream, in_stream, "ATH1", timeout=0.6)
            self.send_cmd(out_stream, in_stream, "ATCAF1", timeout=0.6)
            self.send_cmd(out_stream, in_stream, "ATSP7", timeout=0.7)

            raw_volt = self.send_cmd(out_stream, in_stream, "ATRV", timeout=0.8)
            volt = self.parse_voltage_12v(raw_volt)
            self.update_readings(volt=volt)

            log_lines.append(f"ATZ: {atz} | ATRV: {raw_volt}")
            for bcmd in BASE_CMDS:
                bres = self.send_cmd(out_stream, in_stream, bcmd, timeout=0.85)
                log_lines.append(f"{bcmd}: {bres or '<пусто>'}")
            self.set_log("\n".join(log_lines[-60:]))

            self.probe_pids(out_stream, in_stream, "18DAF107", PIDS_18DAF107, log_lines, open_session=True)
            for hdr in EXTRA_HEADERS_29B:
                self.probe_pids(out_stream, in_stream, hdr, EXTRA_PIDS, log_lines, open_session=False)

            self.send_cmd(out_stream, in_stream, "ATSP6", timeout=0.7)
            for hdr in EXTRA_HEADERS_11B:
                self.probe_pids(out_stream, in_stream, hdr, EXTRA_PIDS, log_lines, open_session=False)

            self.set_log("\n".join(log_lines[-60:]))
            self.set_status("Статус: Сканирование завершено")

        except Exception as exc:
            self.set_status(f"Ошибка: {exc}")
        finally:
            if socket is not None:
                try:
                    socket.close()
                except Exception:
                    pass
            self.set_btn_disabled(False)


if __name__ == "__main__":
    OBDMonitorXNVApp().run()
