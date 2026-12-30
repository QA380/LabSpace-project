import time

number = 0
try:
    while True:
        number += 1
        print(number)
        time.sleep(1)
except KeyboardInterrupt:
    print(f"\nStopped at {number}.")