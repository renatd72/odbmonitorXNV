import threading
import time
from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from jnius import autoclass

BluetoothAdapter = autoclass("android.bluetooth.BluetoothAdapter")
UUID = autoclass("java.util.UUID")
SPP_UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
DEVICE_NAME = "OBDII"


class OBDMonitorXNVApp(App):
    def build(self):
        self.layout = BoxLayout(orientation="vertical", padding=30, spacing=15)
        self.status_label = Label(text="Статус: Ожидание", font_size="20sp")
        self.soc_label = Label(text="SoC (Заряд): -- %", font_size="28sp", bold=True)
        self.soh_label = Label(text="SOH (Здоровье): -- %", font_size="24sp")
        self.temp_label = Label(text="Температура батареи: -- °C", font_size="24sp")
        self.volt_label = Label(text="12В АКБ: -- В", font_size="20sp")
        self.raw_label = Label(
            text="RAW: --",
            font_size="14sp",
            color=(0.7, 0.7, 0.7, 1),
        )
        self.btn = Button(
            text="Считать данные с X-NV",
            size_hint=(1, 0.22),
            font_size="24sp",
        )
        self.btn.bind(on_press=self.start_read_thread)

        self.layout.add_widget(self.status_label)
        self.layout.add_widget(self.soc_label)
        self.layout.add_widget(self.soh_label)
        self.layout.add_widget(self.temp_label)
        self.layout.add_widget(self.volt_label)
        self.layout.add_widget(self.raw_label)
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
            text = buf.decode("utf-8", errors="ignore")
            if ">" in text:
                break
            time.sleep(0.05)
        return (
            buf.decode("utf-8", errors="ignore")
            .replace(">", "")
            .replace("\r", "")
            .replace("\n", "")
            .strip()
        )

    def parse_voltage_12v(self, raw):
        digits = "".join(ch for ch in raw if ch.isdigit() or ch == ".")
        try:
            val = float(digits)
            if 5.0 <= val <= 20.0:
                return f"{val:.1f}"
        except ValueError:
            pass
        return None

    def parse_soc(self, raw):
        idx = raw.find("620101")
        if idx == -1 or len(raw) < idx + 8:
            return None
        try:
            byte_a = int(raw[idx + 6 : idx + 8], 16)
            soc = min(max(byte_a / 2.55, 0.0), 100.0)
            return f"{soc:.1f}"
        except ValueError:
            return None

    def parse_soh(self, raw):
        idx = raw.find("620101")
        if idx == -1 or len(raw) < idx + 10:
            return None
        try:
            byte_b = int(raw[idx + 8 : idx + 10], 16)
            soh = min(max(float(byte_b), 0.0), 100.0)
            return f"{soh:.1f}"
        except ValueError:
            return None

    def parse_temp(self, raw):
        idx = raw.find("620102")
        if idx == -1 or len(raw) < idx + 8:
            return None
        try:
            temp_byte = int(raw[idx + 6 : idx + 8], 16)
            temp_c = temp_byte - 40
            if -40 <= temp_c <= 100:
                return str(temp_c)
        except ValueError:
            pass
        return None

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
        threading.Thread(target=self.read_obd_data, daemon=True).start()

    def read_obd_data(self):
        socket = None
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

            self.set_status("Статус: Настройка CAN для X-NV...")
            self.send_cmd(out_stream, in_stream, "ATZ", timeout=2.0)
            self.send_cmd(out_stream, in_stream, "ATE0")
            self.send_cmd(out_stream, in_stream, "ATL0")
            self.send_cmd(out_stream, in_stream, "ATS0")
            self.send_cmd(out_stream, in_stream, "ATH1")
            self.send_cmd(out_stream, in_stream, "ATSP6")
            self.send_cmd(out_stream, in_stream, "ATSH 7E4")

            self.set_status("Статус: Чтение данных...")
            raw_volt = self.send_cmd(out_stream, in_stream, "ATRV")
            raw_0101 = self.send_cmd(out_stream, in_stream, "220101", timeout=2.0)
            raw_0102 = self.send_cmd(out_stream, in_stream, "220102", timeout=2.0)

            volt = self.parse_voltage_12v(raw_volt)
            soc = self.parse_soc(raw_0101)
            soh = self.parse_soh(raw_0101)
            temp = self.parse_temp(raw_0102)

            self.update_readings(soc=soc, soh=soh, temp=temp, volt=volt)
            self.set_raw(f"0101: {raw_0101}\n0102: {raw_0102}")
            self.set_status("Статус: Данные обновлены")
        except Exception as exc:
            short_err = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            self.set_status(f"Ошибка: {short_err[:90]}")
        finally:
            if socket is not None:
                try:
                    socket.close()
                except Exception:
                    pass
            self.set_btn_disabled(False)


if __name__ == "__main__":
    OBDMonitorXNVApp().run()
