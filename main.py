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
        self.layout = BoxLayout(orientation="vertical", padding=20, spacing=8)
        self.status_label = Label(
            text="Статус: Ожидание",
            font_size="16sp",
            size_hint=(1, 0.12),
        )
        self.soc_label = Label(
            text="SoC (Заряд): -- %",
            font_size="22sp",
            bold=True,
            size_hint=(1, 0.08),
        )
        self.soh_label = Label(
            text="SOH (Здоровье): -- %",
            font_size="19sp",
            size_hint=(1, 0.08),
        )
        self.temp_label = Label(
            text="Температура батареи: -- °C",
            font_size="19sp",
            size_hint=(1, 0.08),
        )
        self.volt_label = Label(
            text="12В АКБ: -- В",
            font_size="18sp",
            size_hint=(1, 0.08),
        )

        scroll = ScrollView(size_hint=(1, 0.36))
        self.raw_label = Label(
            text="Нажмите кнопку для подключения и сканирования X-NV",
            font_size="13sp",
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
            text="Считать / Сканировать X-NV",
            size_hint=(1, 0.2),
            font_size="20sp",
        )
        self.btn.bind(on_press=self.start_read_thread)

        self.layout.add_widget(self.status_label)
        self.layout.add_widget(self.soc_label)
        self.layout.add_widget(self.soh_label)
        self.layout.add_widget(self.temp_label)
        self.layout.add_widget(self.volt_label)
        self.layout.add_widget(scroll)
        self.layout.add_widget(self.btn)
        return self.layout

    def set_status(self, text):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", text))

    def set_raw(self, text):
        Clock.schedule_once(lambda dt: setattr(self.raw_label, "text", text))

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

    def parse_voltage_12v(self, raw):
        cleaned = "".join(ch for ch in raw if ch.isdigit() or ch == ".")
        try:
            val = float(cleaned)
            if 5.0 <= val <= 20.0:
                return f"{val:.1f}"
        except ValueError:
            pass
        return None

    def _find_obd_device(self, adapter):
        bonded = adapter.getBondedDevices()
        if bonded is None:
            return None
        devices = list(bonded.toArray())
        for d in devices:
            name = (d.getName() or "").strip()
            if name == DEVICE_NAME or "OBD" in name.upper():
                return d
        for d in devices:
            name = (d.getName() or "").strip()
            if "ELM" in name.upper() or "VGATE" in name.upper() or "V-LINK" in name.upper():
                return d
        return devices[0] if devices else None

    def _connect_rfcomm(self, device):
        last_err = None
        attempts = [
            ("Secure SPP", lambda d: d.createRfcommSocketToServiceRecord(SPP_UUID)),
            ("Insecure SPP", lambda d: d.createInsecureRfcommSocketToServiceRecord(SPP_UUID)),
            (
                "Channel 1",
                lambda d: d.javaClass.getMethod(
                    "createRfcommSocket", autoclass("java.lang.Integer").TYPE
                ).invoke(d, 1),
            ),
        ]
        for label, factory in attempts:
            sock = None
            try:
                self.set_status(f"Статус: {label}...")
                sock = factory(device)
                sock.connect()
                return sock
            except Exception as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                time.sleep(0.4)
        raise last_err

    def start_read_thread(self, instance):
        self.set_btn_disabled(True)
        threading.Thread(target=self.run_scan, daemon=True).start()

    def run_scan(self):
        socket = None
        lines = []
        try:
            adapter = BluetoothAdapter.getDefaultAdapter()
            if not adapter or not adapter.isEnabled():
                self.set_status("Ошибка: Включите Bluetooth")
                return

            target_device = self._find_obd_device(adapter)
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

            raw_volt = self.send_cmd(out_stream, in_stream, "ATRV")
            volt = self.parse_voltage_12v(raw_volt)
            if volt:
                self.update_readings(volt=volt)
            lines.append(f"ATZ: {ati} | ATRV: {raw_volt}")

            self.set_status("Статус: Поиск протокола и блоков...")
            self.send_cmd(out_stream, in_stream, "ATSP0")
            r_0100 = self.send_cmd(out_stream, in_stream, "0100", timeout=2.5)
            dp = self.send_cmd(out_stream, in_stream, "ATDP")
            lines.append(f"ATDP: {dp} | 0100: {r_0100}")

            self.send_cmd(out_stream, in_stream, "ATSP7")
            self.send_cmd(out_stream, in_stream, "ATCP 18")
            found_29 = []
            for ecu in ["01", "02", "10", "11", "14", "15", "18", "1E", "20", "D0", "D1", "E0", "E4", "F0"]:
                self.send_cmd(out_stream, in_stream, f"ATSH DA{ecu}F1")
                resp = self.send_cmd(out_stream, in_stream, "1001", timeout=0.5)
                if resp and "NO DATA" not in resp and "ERROR" not in resp and "?" not in resp:
                    found_29.append(f"DA{ecu}F1 -> {resp}")
            lines.append("29-bit: " + ("; ".join(found_29) if found_29 else "нет ответа"))

            self.send_cmd(out_stream, in_stream, "ATSP6")
            found_11 = []
            for hid in ["7E0", "7E1", "7E2", "7E3", "7E4", "7E5", "7E6", "7E7"]:
                self.send_cmd(out_stream, in_stream, f"ATSH {hid}")
                resp = self.send_cmd(out_stream, in_stream, "1001", timeout=0.5)
                if resp and "NO DATA" not in resp and "ERROR" not in resp and "?" not in resp:
                    found_11.append(f"{hid} -> {resp}")
            lines.append("11-bit: " + ("; ".join(found_11) if found_11 else "нет ответа"))

            self.set_raw("\n".join(lines))
            self.set_status("Статус: Готово")
        except Exception as exc:
            short_err = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            self.set_status(f"Ошибка: {short_err[:85]}")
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
