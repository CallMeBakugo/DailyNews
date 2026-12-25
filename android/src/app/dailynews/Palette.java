package app.dailynews;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.view.Window;
import android.view.WindowInsetsController;
import java.util.Locale;

final class Palette {
    enum Choice {
        HACKERMAN("Hackerman", "NewsTheme"),
        GREEN("Green", "NewsGreen"),
        CATPPUCCIN("Catppuccin", "NewsCatppuccin");

        final String label, style, key;

        Choice(String label, String style) {
            this.label = label;
            this.style = style;
            key = name().toLowerCase(Locale.ROOT);
        }
    }

    static final int LIST_CACHE_HINT = Color.TRANSPARENT;
    final Choice choice;
    final int background, foreground, secondary, accent, divider, preview;

    private static SharedPreferences preferences(Context context) {
        return context.getSharedPreferences("appearance", Context.MODE_PRIVATE);
    }

    static Palette load(Activity activity) {
        String key = preferences(activity).getString("theme", "hackerman");
        for (Choice choice : Choice.values())
            if (choice.key.equals(key))
                return new Palette(activity, choice);
        return new Palette(activity, Choice.HACKERMAN);
    }

    // build.sh compiles Java before linking resources, so there is no generated app R class.
    private Palette(Activity activity, Choice choice) {
        this.choice = choice;
        activity.setTheme(activity.getResources().getIdentifier(choice.style, "style", activity.getPackageName()));
        background = color(activity, "background");
        foreground = color(activity, "foreground");
        secondary = color(activity, "secondary");
        accent = color(activity, "accent");
        divider = color(activity, "divider");
        preview = color(activity, "preview");
    }

    private int color(Activity activity, String role) {
        int id = activity.getResources().getIdentifier(choice.key + "_" + role, "color", activity.getPackageName());
        return activity.getColor(id);
    }

    static Palette select(Activity activity, Choice choice) {
        preferences(activity).edit().putString("theme", choice.key).apply();
        Palette palette = new Palette(activity, choice);
        // The existing window has already consumed its style. Update it along with the new views.
        Window window = activity.getWindow();
        window.setBackgroundDrawable(new ColorDrawable(palette.background));
        window.setStatusBarColor(palette.background);
        window.setNavigationBarColor(palette.background);
        int lightBars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
            | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        window.getInsetsController().setSystemBarsAppearance(choice == Choice.GREEN ? lightBars : 0, lightBars);
        return palette;
    }
}
