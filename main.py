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


class OBDMonitorXNVApp(App):
    def build(self):
        self.layout = BoxLayout(orientation="vertical", padding=24, spacing=12)
        self.status_label = Label(
            text="Статус: Ожидание (включите READY на авто)",
            font_size="18sp",
            size_hint=(1, 0.12),
        )
        self.volt_label = Label(
            text="12В АКБ: -- В",
            font_size="22sp",
            bold=True,
            size_hint=(1, 0.1),
        )

        scroll = ScrollView(size_hint=(1, 0.58))
        self.raw_label = Label(
            text="Нажмите кнопку ниже для сканирования блоков Honda X-NV...",
            font_size="14sp",
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        self.raw_label.bind(
            width=lambda inst, val: setattr(inst, "text_size", (val, None)),
            texture_size=lambda inst, val: setattr(inst, "height", val[1] + 20),
        )
        scroll.add_widget(self.raw_label)

        self.btn = Button(
            text="Просканировать блоки X-NV",
            size_hint=(1, 0.2),
            font_size="22sp",
        )
        self.btn.bind(on_press=self.start_read_thread)

        self.layout.add_widget(self.status_label)
        self.layout.add_widget(self.volt_label)
        self.layout.add_widget(scroll)
        self.layout.add_widget(self.btn)
        return self.layout

    def set_status(self, text):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", text))

    def set_raw(self, text):
        Clock.schedule_once(lambda dt: setattr(self.raw_label, "text", text))

    def set_volt(self, text):
        Clock.schedule_once(lambda dt: setattr(self.volt_label, "text", text))

    def set_btn_disabled(self, disabled):
        Clock.schedule_once(lambda dt: setattr(self.btn, "disabled", disabled))

    def send_cmd(self, out_stream, in_stream, cmd, timeout=1.5):
        out_stream.write((cmd + "\r").encode("utf-8"))
        out_stream.flush()
        deadline = time.time() + timeout
        buf = bytearray()
        while time.time() < deadline:
            while in_stream.available() > 0:
                b = in_stream.read()
                if b != -1:
                    buf.append(b)
            if b">" in buf:
                break
            time.sleep(0.04)
        return (
            buf.decode("utf-8", errors="ignore")
            .replace(">", "")
            .replace("\r", " ")
            .replace("\n", " ")
            .strip()
        )

    def _connect_rfcomm(self, device):
        try:
            sock = device.createRfcommSocketToServiceRecord(SPP_UUID)
            sock.connect()
            return sock
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            time.sleep(0.3)
            self.set_status("Статус: Повтор по Insecure RFCOMM...")
            sock = device.createInsecureRfcommSocketToServiceRecord(SPP_UUID)
            sock.connect()
            return sock

    def start_read_thread(self, instance):
        self.set_btn_disabled(True)
        threading.Thread(target=self.scan_xnv, daemon=True).start()

    def scan_xnv(self):
        socket = None
        lines = []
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
                    ):
                        target_device = device
                        break

            if not target_device:
                self.set_status(f"Ошибка: '{DEVICE_NAME}' не в сопряжённых")
                return

            socket = self._connect_rfcomm(target_device)
            out_stream = socket.getOutputStream()
            in_stream = socket.getInputStream()

            ati = self.send_cmd(out_stream, in_stream, "ATZ", timeout=2.0)
            self.send_cmd(out_stream, in_stream, "ATE0")
            self.send_cmd(out_stream, in_stream, "ATL0")
            self.send_cmd(out_stream, in_stream, "ATS1")
            self.send_cmd(out_stream, in_stream, "ATH1")
            self.send_cmd(out_stream, in_stream, "ATST32")

            volt = self.send_cmd(out_stream, in_stream, "ATRV")
            self.set_volt(f"12В АКБ: {volt}")
            lines.append(f"Adapter: {ati} | V={volt}")

            # 1. Автопоиск протокола (ATSP0) и стандартный запрос 0100
            self.set_status("Статус: Проверка ATSP0 (автопротокол)...")
            self.send_cmd(out_stream, in_stream, "ATSP0")
            r_0100 = self.send_cmd(out_stream, in_stream, "0100", timeout=3.0)
            dp = self.send_cmd(out_stream, in_stream, "ATDP")
            dpn = self.send_cmd(out_stream, in_stream, "ATDPN")
            lines.append(f"ATDP: {dp} ({dpn})")
            lines.append(f"0100: {r_0100}")

            # 2. Проверка 29-bit CAN 500k (стандарт Honda UDS)
            self.set_status("Статус: Проверка 29-bit CAN (ATSP7)...")
            self.send_cmd(out_stream, in_stream, "ATSP7")
            self.send_cmd(out_stream, in_stream, "ATCP 18")
            self.send_cmd(out_stream, in_stream, "ATSH DB33F1")
            r_29_func = self.send_cmd(out_stream, in_stream, "0100", timeout=2.0)
            r_29_uds = self.send_cmd(out_stream, in_stream, "1001", timeout=2.0)
            lines.append(f"29bit 0100: {r_29_func}")
            lines.append(f"29bit 1001: {r_29_uds}")

            # 3. Перебор 29-bit адресов блоков Honda (01..20, D0..F5)
            self.set_status("Статус: Поиск блоков на 29-bit CAN...")
            found_29 = []
            for ecu in ["01", "02", "10", "11", "14", "15", "18", "1E", "20", "D0", "D1", "E0", "E4", "F0"]:
                self.send_cmd(out_stream, in_stream, f"ATSH DA{ecu}F1")
                resp = self.send_cmd(out_stream, in_stream, "1001", timeout=0.6)
                if resp and "NO DATA" not in resp and "ERROR" not in resp and "?" not in resp:
                    found_29.append(f"DA{ecu}F1 -> {resp}")
            lines.append("29bit ECUs: " + ("; ".join(found_29) if found_29 else "нет ответа"))

            # 4. Перебор 11-bit адресов блоков (7E0..7E7)
            self.set_status("Статус: Поиск блоков на 11-bit CAN...")
            self.send_cmd(out_stream, in_stream, "ATSP6")
            found_11 = []
            for hid in ["7E0", "7E1", "7E2", "7E3", "7E4", "7E5", "7E6", "7E7"]:
                self.send_cmd(out_stream, in_stream, f"ATSH {hid}")
                resp = self.send_cmd(out_stream, in_stream, "1001", timeout=0.6)
                if resp and "NO DATA" not in resp and "ERROR" not in resp and "?" not in resp:
                    found_11.append(f"{hid} -> {resp}")
            lines.append("11bit ECUs: " + ("; ".join(found_11) if found_11 else "нет ответа"))

            self.set_raw("\n".join(lines))
            self.set_status("Статус: Скан завершён! Сделайте скрин экрана")
        except Exception as exc:
            short_err = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            self.set_status(f"Ошибка: {short_err[:80]}")
            if lines:
                self.set_raw("\n".join(lines))
        finally:
            if socket is not None:
                try:
                    socket.close()
                except Exception:
                    pass
            self.set_btn_disabled(False)


if __name__ == "__main__":
    OBDMonitorXNVApp().run()
