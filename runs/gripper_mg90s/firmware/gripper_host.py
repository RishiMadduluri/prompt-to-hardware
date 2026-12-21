# Host-side helper (pip install pyserial). Usage: python gripper_host.py /dev/ttyACM0 close
import sys, time, serial
port, cmd = sys.argv[1], sys.argv[2]
s = serial.Serial(port, 115200, timeout=2); time.sleep(2)
s.write({'open': b'o', 'close': b'c', 'center': b'z'}.get(cmd, f'p {cmd}\n'.encode()))
print(s.readline().decode().strip())
