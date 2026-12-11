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

TARGET_ADDRS_29B = ["07", "08", "10", "11", "18", "48", "49", "50", "58", "7E", "E0", "E2"]

FAST_PIDS = (
    [f"21{i:02X}" for i in range(0x00, 0x20)]
    + [f"2201{i:02X}" for i in range(0x00, 0x20)]
    + ["224801", "224901", "22D001", "22D101", "22F190"]
)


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
                self.soc_label.text = f"SoC (Заряд): {soc}"
            if soh is not None:
                self.soh_label.text = f"SOH (Здоровье): {soh}"
            if temp is not None:
                self.temp_label.text = f"Температура батареи: {temp}"
            if volt is not None:
                self.volt_label.text = f"12В АКБ: {volt} В"

        Clock.schedule_once(_apply)

    def drain_input(self, in_stream):
        while in_stream.available() > 0:
            if in_stream.read() == -1:
                break

    def send_cmd(self, out_stream, in_stream, cmd, timeout=0.35):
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
            time.sleep(0.01)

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

    def is_valid_response_for_addr(self, resp, addr_hex):
        if not resp:
            return False
        upper = resp.upper()
        if any(bad in upper for bad in ("NO DATA", "ERROR", "?", "SEARCHING", "UNABLE TO CONNECT", "BUS INIT")):
            return False
        tokens = upper.split()
        can_ids = [t for t in tokens if len(t) == 8 and t.startswith("18DA")]
        expected_rx = f"18DA{addr_hex.upper()}F1"
        if can_ids:
            return expected_rx in can_ids
        return any(t in ("62", "61", "50") for t in tokens)

    def start_read_thread(self, instance):
        self.set_btn_disabled(True)
        threading.Thread(target=self.read_obd_data, daemon=True).start()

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

            self.set_status("Статус: Инициализация...")
            atz = self.send_cmd(out_stream, in_stream, "ATZ", timeout=1.3)
            self.send_cmd(out_stream, in_stream, "ATE0", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATL0", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATS1", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATH1", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATCAF1", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATST08", timeout=0.3)
            self.send_cmd(out_stream, in_stream, "ATSP7", timeout=0.45)

            raw_volt = self.send_cmd(out_stream, in_stream, "ATRV", timeout=0.4)
            volt = self.parse_voltage_12v(raw_volt)
            self.update_readings(volt=volt)

            atdp = self.send_cmd(out_stream, in_stream, "ATDP", timeout=0.4)
            log_lines.append(f"{atz} | {raw_volt} | {atdp}")
            self.set_log("\n".join(log_lines[-100:]))

            seen = set()
            for addr in TARGET_ADDRS_29B:
                tx_hdr = f"18DAF1{addr}"
                rx_hdr = f"18DA{addr}F1"
                self.set_status(f"Статус: TX {tx_hdr}")
                self.send_cmd(out_stream, in_stream, f"ATSH {tx_hdr}", timeout=0.25)
                self.send_cmd(out_stream, in_stream, f"ATCRA {rx_hdr}", timeout=0.25)

                s_resp = self.send_cmd(out_stream, in_stream, "1003", timeout=0.3)
                if self.is_valid_response_for_addr(s_resp, addr):
                    key = f"{addr}:1003:{s_resp}"
                    if key not in seen:
                        seen.add(key)
                        log_lines.append(f"[{tx_hdr}] 1003 -> {s_resp}")
                        self.set_log("\n".join(log_lines[-100:]))

                for pid in FAST_PIDS:
                    resp = self.send_cmd(out_stream, in_stream, pid, timeout=0.28)
                    if self.is_valid_response_for_addr(resp, addr):
                        key = f"{addr}:{pid}:{resp}"
                        if key not in seen:
                            seen.add(key)
                            log_lines.append(f"[{tx_hdr}] {pid} -> {resp}")
                            self.set_log("\n".join(log_lines[-100:]))

            self.send_cmd(out_stream, in_stream, "ATAR", timeout=0.3)
            if len(log_lines) <= 1:
                log_lines.append("Ответов по адресам не получено.")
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
