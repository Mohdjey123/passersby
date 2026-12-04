package app.passersby.notes;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.os.SystemClock;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * A small notes app with bugs planted on purpose, for trying Passersby on
 * Android. Started with the extra planted_bugs=off, it has none of them.
 *
 * The planted bugs:
 *  1. An empty title makes the app crash instead of saying what is wrong.
 *  2. Tapping "Add" twice quickly adds the note twice.
 *  3. The colour of a note is not saved: after a restart every note is Blue.
 *  4. What was typed into "Title" is lost when the phone is turned.
 *  5. With no notes, the summary says "NaN".
 *  6. The sort button has no name for screen readers.
 *  7. Sorting blocks the app for seven seconds.
 *  8. "Delete" next to a note deletes the first note instead.
 */
public class MainActivity extends Activity {
    static final String[] COLOURS = {"Blue", "Green", "Yellow"};

    boolean bugs;
    final List<String[]> notes = new ArrayList<>();   // title, colour
    String search = "";
    long lastAdd;

    LinearLayout list;
    TextView summary, message;
    EditText title, find;
    Spinner colour;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        String flag = getIntent().getStringExtra("planted_bugs");
        bugs = flag == null ? prefs().getBoolean("bugs", true) : !flag.equals("off");
        prefs().edit().putBoolean("bugs", bugs).apply();
        load();

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(32, 32, 32, 32);
        // Below the status bar and above the navigation bar.
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            v.setPadding(32 + bars.left, 32 + bars.top, 32 + bars.right, 32 + bars.bottom);
            return WindowInsets.CONSUMED;
        });

        TextView heading = new TextView(this);
        heading.setText("Notes");
        heading.setTextSize(24);
        root.addView(heading);

        title = new EditText(this);
        title.setHint("Title");
        title.setId(1001);   // what was typed comes back after turning the phone
        title.setInputType(InputType.TYPE_CLASS_TEXT);
        title.setSaveEnabled(!bugs);   // 4
        root.addView(title);

        TextView colourLabel = new TextView(this);
        colourLabel.setText("Colour");
        root.addView(colourLabel);
        colour = new Spinner(this);
        colour.setContentDescription("Colour");
        colour.setId(1003);
        colour.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, COLOURS));
        root.addView(colour);

        message = new TextView(this);
        message.setTextColor(Color.rgb(200, 40, 40));
        root.addView(message);

        Button add = new Button(this);
        add.setText("Add");
        add.setOnClickListener(v -> add());
        root.addView(add);

        LinearLayout row = new LinearLayout(this);
        find = new EditText(this);
        find.setHint("Search");
        find.setId(1002);
        find.setInputType(InputType.TYPE_CLASS_TEXT);
        row.addView(find, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        Button go = new Button(this);
        go.setText("Find");
        go.setOnClickListener(v -> { search = find.getText().toString(); show(); });
        row.addView(go);
        ImageButton sort = new ImageButton(this);
        sort.setImageResource(android.R.drawable.ic_menu_sort_by_size);
        if (!bugs) sort.setContentDescription("Sort");   // 6
        sort.setOnClickListener(v -> sort());
        row.addView(sort);
        root.addView(row);

        summary = new TextView(this);
        root.addView(summary);

        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(list);
        root.addView(scroll, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));

        setContentView(root);
        show();
    }

    SharedPreferences prefs() {
        return getSharedPreferences("notes", MODE_PRIVATE);
    }

    void load() {
        notes.clear();
        String text = prefs().getString("notes", "");
        for (String line : text.split("\n")) {
            if (line.isEmpty()) continue;
            String[] parts = line.split("\t", -1);
            notes.add(new String[]{parts[0], parts.length > 1 ? parts[1] : "Blue"});
        }
    }

    void save() {
        StringBuilder text = new StringBuilder();
        for (String[] n : notes) {
            text.append(n[0].replace("\n", " ").replace("\t", " "));
            if (!bugs) text.append('\t').append(n[1]);   // 3
            text.append('\n');
        }
        prefs().edit().putString("notes", text.toString()).apply();
    }

    void add() {
        String t = title.getText().toString().trim();
        long now = SystemClock.uptimeMillis();
        if (!bugs) {
            if (t.isEmpty()) {
                message.setText("Please write a title");
                return;
            }
            if (now - lastAdd < 800 && !notes.isEmpty() && notes.get(notes.size() - 1)[0].equals(t)) return;   // 2
        }
        lastAdd = now;
        // 1: an empty title has no first letter.
        String shown = t.charAt(0) + t.substring(1);
        notes.add(new String[]{shown, COLOURS[colour.getSelectedItemPosition()]});
        message.setText("");
        // A search would hide the new note.
        search = "";
        find.setText("");
        save();
        if (!bugs) title.setText("");
        else title.postDelayed(() -> title.setText(""), 300);   // leaves time for a second tap
        show();
    }

    void delete(int index) {
        notes.remove(bugs ? 0 : index);   // 8
        save();
        show();
    }

    void sort() {
        if (bugs) SystemClock.sleep(7000);   // 7
        Collections.sort(notes, (a, b) -> a[0].compareToIgnoreCase(b[0]));
        save();
        show();
    }

    void show() {
        list.removeAllViews();
        int total = 0;
        for (String[] n : notes) total += n[0].length();
        if (notes.isEmpty() && !bugs) summary.setText("No notes yet");
        else summary.setText(notes.size() + " notes, " + (float) total / notes.size() + " letters on average");   // 5
        for (int i = 0; i < notes.size(); i++) {
            String[] n = notes.get(i);
            if (!search.isEmpty() && !n[0].toLowerCase().contains(search.toLowerCase())) continue;
            LinearLayout row = new LinearLayout(this);
            TextView text = new TextView(this);
            text.setText(n[0] + " (" + n[1] + ")");
            row.addView(text, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
            Button delete = new Button(this);
            delete.setText("Delete");
            final int index = i;
            delete.setOnClickListener(v -> delete(index));
            row.addView(delete);
            list.addView(row);
        }
    }
}
