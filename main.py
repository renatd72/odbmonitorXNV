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
            ("Channel 1", lambda d: d.javaClass.getMethod("createRfcommSocket", autoclass("java.lang.Integer").TYPE).invoke(d, 1)),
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
