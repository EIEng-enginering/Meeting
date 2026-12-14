"""Optional PC-only QR view: no key or token is written to disk by this function."""
import json

def pairing_qr_matrix(payload):
    import qrcode  # optional dependency, justify as QR encoder only
    qr=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,border=4)
    qr.add_data(json.dumps(payload,ensure_ascii=False,separators=(',',':'))); qr.make(fit=True)
    return qr.get_matrix()
