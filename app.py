import serial, numpy as np, threading, time, logging, random
import serial.tools.list_ports
from flask import Flask, render_template
from flask_socketio import SocketIO
from collections import deque

# Disable verbose Flask/Werkzeug logging
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*", logger=False, engineio_logger=False)

# Global Configuration
CONFIG = {
    'mode': 'demo', # 'real' or 'demo'
    'port': None,
    'baud': 921600
}

def interactive_setup():
    print("\n" + "="*50)
    print(" RuView Radar Lite - Initialization ")
    print("="*50)
    print(" [1] Demo Mode (Simulated Data)")
    print(" [2] Hardware Mode (Requires ESP32 RX)")
    
    choice = input("\n Select mode [1/2] (Default: 1): ").strip()
    
    if choice == '2':
        CONFIG['mode'] = 'real'
        ports = list(serial.tools.list_ports.comports())
        if not ports:
            print("\n [WARN] No serial ports detected. Please connect ESP32.")
            print(" [INFO] Falling back to Demo Mode...\n")
            CONFIG['mode'] = 'demo'
            time.sleep(2)
            return

        print("\n Available Serial Ports:")
        for i, p in enumerate(ports):
            print(f"  [{i+1}] {p.device} ({p.description})")
            
        port_choice = input(f"\n Select ESP32 Port [1-{len(ports)}] (Default: 1): ").strip()
        try:
            idx = int(port_choice) - 1 if port_choice else 0
            CONFIG['port'] = ports[idx].device
        except:
            CONFIG['port'] = ports[0].device
            
        print(f"\n [OK] Hardware Mode Locked: {CONFIG['port']} @ {CONFIG['baud']} bps\n")
    else:
        CONFIG['mode'] = 'demo'
        print("\n [OK] Demo Mode Enabled. Simulating radar data...\n")

def generate_mock_csi_data():
    """ Generate simulated CSI data for demo mode """
    time.sleep(0.03) # Simulate ~30fps sampling rate
    
    base_signal = [random.randint(-15, 15) for _ in range(120)]
    
    # Simulate a motion spike every 8 seconds
    if int(time.time()) % 8 in [0, 1]: 
        base_signal = [x * random.randint(8, 15) for x in base_signal]
        
    return "CSI_DATA,1," + " ".join(map(str, base_signal))

def radar_thread():
    ser = None
    if CONFIG['mode'] == 'real':
        try:
            ser = serial.Serial(CONFIG['port'], CONFIG['baud'], timeout=0.1)
            ser.reset_input_buffer()
        except Exception as e:
            print(f"\n [ERROR] Serial connection failed: {e}\n")
            return

    frame_buffer = deque(maxlen=20) 
    motion_history = deque(maxlen=5)
    last_emit_time = 0

    is_calibrated = False
    calib_std_list = []
    TRIGGER_THRESHOLD = 9999.0
    trigger_streak = 0
    REQUIRED_STREAK = 2  

    print("="*50)
    print(" RuView Radar Lite DSP Engine : ONLINE ")
    print("="*50 + "\n")

    while True:
        try:
            if CONFIG['mode'] == 'real':
                if ser.in_waiting > 4000:
                    ser.reset_input_buffer()
                    ser.readline() 
                    continue
                line = ser.readline().decode('utf-8', errors='ignore').strip()
            else:
                line = generate_mock_csi_data()
            
            if not line or "CSI_DATA" not in line:
                continue
                
            parts = line.split(',')
            if len(parts) >= 3:
                raw_str = parts[2].strip()
                raw_array = np.array([int(x) for x in raw_str.split()], dtype=float)
                
                if len(raw_array) % 2 != 0: continue
                    
                I = raw_array[0::2]
                Q = raw_array[1::2]
                amplitude_data = np.sqrt(I**2 + Q**2)
                
                current_data = amplitude_data[5:-5] if len(amplitude_data) > 20 else amplitude_data
                
                frame_buffer.append(current_data)
                if len(frame_buffer) < 20: continue
                    
                buffer_array = np.array(frame_buffer)
                std_matrix = np.std(buffer_array, axis=0)
                
                top_5_fluctuations = np.sort(std_matrix)[-5:]
                current_volatility = np.mean(top_5_fluctuations)
                
                if not is_calibrated:
                    calib_std_list.append(current_volatility)
                    print(f" [SYSTEM] Calibrating static environment... {len(calib_std_list)}/50  ", end="\r")
                    if len(calib_std_list) >= 50:
                        base_noise = np.mean(calib_std_list)
                        TRIGGER_THRESHOLD = base_noise * 1.5 + 3.0 
                        is_calibrated = True
                        print(f"\n [OK] Calibration Done | Noise: {base_noise:.1f} | Threshold: {TRIGGER_THRESHOLD:.1f}\n")
                    continue
                
                if current_volatility > TRIGGER_THRESHOLD:
                    trigger_streak += 1
                else:
                    trigger_streak = 0

                raw_motion = (current_volatility - base_noise) * 5.0 if trigger_streak >= REQUIRED_STREAK else 0 
                    
                motion_history.append(raw_motion)
                final_motion = np.mean(motion_history) if len(motion_history) > 0 else 0
                
                now = time.time()
                if now - last_emit_time > 0.03:
                    socketio.emit('radar_update', {'motion': final_motion})
                    last_emit_time = now
                    
                    if final_motion > 0:
                        print(f" [ALERT] INTRUSION | Volatility: {current_volatility:.1f} (Thr:{TRIGGER_THRESHOLD:.1f})  ", end="\r")
                    else:
                        print(f" [INFO] SECURE     | Volatility: {current_volatility:.1f}                  ", end="\r")
                            
        except Exception:
            continue

# Start interactive setup, then background DSP thread
interactive_setup()
threading.Thread(target=radar_thread, daemon=True).start()

@app.route('/')
def index(): 
    return render_template('index.html')

if __name__ == '__main__':
    print(f"\n [OK] Web Dashboard running at: http://127.0.0.1:5000\n")
    socketio.run(app, host='0.0.0.0', port=5000, log_output=False)