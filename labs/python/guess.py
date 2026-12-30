import random

secret = random.randint(1, 20)
tries = 0
while True:
    text = input("Guess a number from 1 to 20: ")
    if not text.isdigit():
        print("Please type a number.")
        continue
    tries += 1
    guess = int(text)
    if guess == secret:
        print(f"Correct! You needed {tries} tries.")
        break
    print("Too low." if guess < secret else "Too high.")