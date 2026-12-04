# Event Registration (Programming Lab-I)

Students register for club fest events. No event can ever go over its seat limit.

## How to run

```
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 in your browser.
Manager password: `admin123`

The database file `events.db` is created on first run with 3 sample events.
Delete `events.db` to start fresh.

## Demo steps

1. Open **Quiz Night** (2 seats). Register two students.
2. Try a third student: the app refuses ("this event is full").
3. Go to **Cancel**, enter registration no. + roll no. of one student.
4. Register the third student again: it works now.

## Front-end notes

- A calm "invitation" style: ivory paper, ink text, a thin gold accent,
  Cormorant Garamond for headings and Inter for text.
- Home page: a hero with an "Admit one" card for the next open event, the
  programme (every event with its date, seats bar and buttons), three steps,
  a short FAQ and a closing band.
- Built for smoothness: no blur filters, no 3D, no animation loops. The only
  motion is a gentle fade-in as sections scroll into view (`static/fest.js`),
  and it switches off if the computer asks for reduced motion.
- Works on phones: the menu folds into a button and the event rows stack.
- Fonts load from Google Fonts, so the full look needs internet. The app still
  works offline with normal system fonts.
