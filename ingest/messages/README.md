# Messages reader notes

- The clients WhatsApp export stops on 30 November. The `this-week` export contains it plus the newer messages, so the reader uses the `this-week` copy.
- The export has multiple lines for some timestamps, including attached-photo lines and captions. Those are combined under the timestamp-based message ID; attachment names are retained and text lines are joined.
- The 20 November Bluebell bank-details email uses `accounts@bluebell-coffee.test`, while other Bluebell emails use `bluebellcoffee.test`. The reader keeps the sender as written.
- The voice note attachment is linked to its matching transcript in `this-week/larkhall/transcripts/`; its message body is the transcript text.
