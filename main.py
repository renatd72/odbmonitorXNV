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

HEADERS_29B = ["18DAF107", "18DAF108", "18DAF110", "18DAF111", "18DAF118", "18DAF158", "18DAF1E0", "18DAF1E2"]
HEADERS_11B = ["7E0", "7E2", "7E4", "7E6", "7E7", "7EB", "79B"]
TEST_PIDS = ["2101", "2102", "220101", "220102", "224801", "224901", "22F190"]


class OBDMonitorXNVApp(App):
    def build(self):
        root = BoxLayout(orientation="vertical", padding=24, spacing=12)

        self.status_label = Label(text="Статус: Ожидание", font_size="18sp", size_hint_y=None, height="36dp")
        self.soc_label = Label(text="SoC (Заряд): -- %", font_size="24sp", bold=True, size_hint_y=None, height="40dp")
        self.soh_label = Label(text="SOH (Здоровье): -- %", font_size="20sp", size_hint_y=None, height="34dp")
        self.temp_label = Label(text="Температура батареи: -- °C", font_size="22sp", size_hint_y=None, height="36dp")
        self.volt_label = Label(text="12В АКБ: -- В", font_size="18sp", size_hint_y=None, height="32dp")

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

        self.btn = Button(text="Сканировать X-NV", size_hint=(1, None), height="64dp", font_size="20sp")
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

    def update_volt(self, volt):
        if volt is not None:
            Clock.schedule_once(lambda dt: setattr(self.volt_label, "text", f"12В АКБ: {volt} В"))

    def drain_input(self, in_stream):
        while in_stream.available() > 0:
            if in_stream.read() == -1:
                break

    def send_cmd(self, out_stream, in_stream, cmd, timeout=0.4):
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
            if ">" in buf.decode("utf-8", errors="ignore"):
                break
            time.sleep(0.01)

        cleaned = buf.decode("utf-8", errors="ignore").replace(">", "").replace("\r", " ").replace("\n", " ")
        return " ".join(cleaned.split())

    def sniff_bus(self, out_stream, in_stream, duration=1.2):
        self.drain_input(in_stream)
        out_stream.write(b"ATMA\r")
        out_stream.flush()
        time.sleep(duration)
        out_stream.write(b"\r")
        out_stream.flush()
        time.sleep(0.25)

        buf = bytearray()
        while in_stream.available() > 0:
            b = in_stream.read()
            if b != -1:
                buf.append(b)
        self.drain_input(in_stream)

        lines = []
        for line in buf.decode("utf-8", errors="ignore").replace("\r", "\n").split("\n"):
            s = " ".join(line.split())
            if s and "ATMA" not in s and ">" not in s:
                lines.append(s)
        return lines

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

    def read_obd_data(self):
        socket = None
        log_lines = []
        try:
            self.set_status("Статус: Подключение...")
            adapter = BluetoothAdapter.getDefaultAdapter()
            if not adapter or not adapter.isEnabled():
                self.set_status("Ошибка: Включите Bluetooth")
                return

            target_device = None
            bonded = adapter.getBondedDevices()
            if bonded is not None:
                for device in bonded.toArray():
                    name = device.getName()
                    if name and any(k in name.upper() for k in ("OBDII", "ELM", "VGATE", "OBD")):
                        target_device = device
                        break

            if not target_device:
                self.set_status("Ошибка: адаптер не в сопряжённых")
                return

            socket = target_device.createRfcommSocketToServiceRecord(SPP_UUID)
            socket.connect()
            out_stream = socket.getOutputStream()
            in_stream = socket.getInputStream()

            atz = self.send_cmd(out_stream, in_stream, "ATZ", timeout=1.3)
            for c in ("ATE0", "ATL0", "ATS1", "ATH1", "ATAR", "ATCAF1", "ATST10"):
                self.send_cmd(out_stream, in_stream, c, timeout=0.3)

            raw_volt = self.send_cmd(out_stream, in_stream, "ATRV", timeout=0.4)
            self.update_volt(self.parse_voltage_12v(raw_volt))
            log_lines.append(f"v2 | {atz} | {raw_volt}")
            self.set_log("\n".join(log_lines[-100:]))

            # 1. Протокол 7 (29-bit CAN 500k)
            self.set_status("Статус: CAN 29-bit (ATSP7)")
            self.send_cmd(out_stream, in_stream, "ATSP7", timeout=0.45)
            for hdr in HEADERS_29B:
                self.send_cmd(out_stream, in_stream, f"ATSH {hdr}", timeout=0.25)
                for pid in TEST_PIDS:
                    resp = self.send_cmd(out_stream, in_stream, pid, timeout=0.3)
                    if resp and not any(bad in resp.upper() for bad in ("NO DATA", "ERROR", "?")):
                        log_lines.append(f"[29b {hdr}] {pid} -> {resp}")
                        self.set_log("\n".join(log_lines[-100:]))

            # 2. Протокол 6 (11-bit CAN 500k)
            self.set_status("Статус: CAN 11-bit (ATSP6)")
            self.send_cmd(out_stream, in_stream, "ATSP6", timeout=0.45)
            for hdr in HEADERS_11B:
                self.send_cmd(out_stream, in_stream, f"ATSH {hdr}", timeout=0.25)
                for pid in TEST_PIDS:
                    resp = self.send_cmd(out_stream, in_stream, pid, timeout=0.3)
                    if resp and not any(bad in resp.upper() for bad in ("NO DATA", "ERROR", "?")):
                        log_lines.append(f"[11b {hdr}] {pid} -> {resp}")
                        self.set_log("\n".join(log_lines[-100:]))

            # 3. Короткий снимок трафика шины
            self.set_status("Статус: Снимок шины ATMA...")
            raw_frames = self.sniff_bus(out_stream, in_stream, duration=1.0)
            unique_frames = []
            for fr in raw_frames:
                if fr not in unique_frames:
                    unique_frames.append(fr)
            for fr in unique_frames[:15]:
                log_lines.append(f"[BUS] {fr}")

            self.set_log("\n".join(log_lines[-100:]))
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
