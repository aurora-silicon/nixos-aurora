/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Based on fedora-aurora's cc-click-level.h. */
#pragma once

#include <adwaita.h>
#include <glib/gi18n.h>

#define CLICK_HELPER "/usr/libexec/aurora-trackpad-click"

static const char *const click_levels[] = {"light", "medium", "firm", NULL};
static const char *const force_keys[] = {"none", "info", "f13", NULL};

static void click_refresh (AdwComboRow *row);

static gboolean
is_force_row (AdwComboRow *row)
{
    return g_object_get_data (G_OBJECT (row), "force-key") != NULL;
}

static void
click_read (GObject *source, GAsyncResult *result, gpointer data)
{
    g_autoptr (AdwComboRow) row = data;
    GSubprocess *helper = G_SUBPROCESS (source);
    gboolean force = is_force_row (row);
    const char *const *values = force ? force_keys : click_levels;
    g_autofree char *output = NULL;
    g_auto (GStrv) fields = NULL;
    const char *subtitle = _("Applies to all users");
    guint selected = 0;
    gboolean valid = FALSE;

    if (g_subprocess_communicate_utf8_finish (helper, result, &output, NULL, NULL) &&
        g_subprocess_get_successful (helper) && output) {
        fields = g_strsplit (g_strchomp (output), " ", -1);
        if (g_strv_length (fields) == (force ? 2u : 1u) && g_strv_contains (values, fields[0])) {
            while (values[selected] && !g_str_equal (values[selected], fields[force ? 1 : 0]))
                selected++;
            valid = values[selected] != NULL;
            if (force && !g_str_equal (fields[0], fields[1]))
                subtitle = _("Saved for all users. Takes effect the next time the driver loads");
        }
    }

    if (valid) {
        /* Keep the row insensitive until selection notification has run. */
        adw_combo_row_set_selected (row, selected);
        if (g_object_get_data (G_OBJECT (row), "click-error"))
            subtitle = _("Could not save the trackpad setting");
        adw_action_row_set_subtitle (ADW_ACTION_ROW (row), subtitle);
    }
    gtk_widget_set_visible (GTK_WIDGET (row), valid);
    gtk_widget_set_sensitive (GTK_WIDGET (row), TRUE);
    if (g_object_steal_data (G_OBJECT (row), "click-refresh-pending"))
        click_refresh (row);
}

static void
click_refresh (AdwComboRow *row)
{
    g_autoptr (GSubprocess) helper = NULL;

    if (!gtk_widget_get_sensitive (GTK_WIDGET (row))) {
        /* A device event arrived during a probe or write. */
        g_object_set_data (G_OBJECT (row), "click-refresh-pending", GINT_TO_POINTER (1));
        return;
    }

    g_object_set_data (G_OBJECT (row), "click-refresh-pending", NULL);
    helper = g_subprocess_new (G_SUBPROCESS_FLAGS_STDOUT_PIPE | G_SUBPROCESS_FLAGS_STDERR_SILENCE,
                               NULL, CLICK_HELPER, is_force_row (row) ? "--force" : NULL, NULL);
    if (!helper) {
        gtk_widget_set_visible (GTK_WIDGET (row), FALSE);
        return;
    }
    gtk_widget_set_sensitive (GTK_WIDGET (row), FALSE);
    g_subprocess_communicate_utf8_async (helper, NULL, NULL, click_read, g_object_ref (row));
}

static void
click_finish (AdwComboRow *row, gboolean success)
{
    g_object_set_data (G_OBJECT (row), "click-error", GINT_TO_POINTER (!success));
    gtk_widget_set_sensitive (GTK_WIDGET (row), TRUE);
    click_refresh (row);
}

static void
click_written (GObject *source, GAsyncResult *result, gpointer data)
{
    g_autoptr (AdwComboRow) row = data;

    click_finish (row, g_subprocess_wait_check_finish (G_SUBPROCESS (source), result, NULL));
}

static void
click_changed (AdwComboRow *row, GParamSpec *pspec, gpointer data)
{
    guint selected = adw_combo_row_get_selected (row);
    gboolean force = is_force_row (row);
    const char *const *values = force ? force_keys : click_levels;
    g_autofree char *argument = NULL;
    g_autoptr (GSubprocess) helper = NULL;

    if (!gtk_widget_get_sensitive (GTK_WIDGET (row)) ||
        selected >= (force ? G_N_ELEMENTS (force_keys) : G_N_ELEMENTS (click_levels)) - 1)
        return;

    gtk_widget_set_sensitive (GTK_WIDGET (row), FALSE);
    argument = g_strconcat (force ? "force-" : "", values[selected], NULL);
    helper = g_subprocess_new (G_SUBPROCESS_FLAGS_NONE, NULL, "/usr/bin/pkexec", "--disable-internal-agent",
                               CLICK_HELPER, argument, NULL);
    if (!helper) {
        click_finish (row, FALSE);
        return;
    }
    g_subprocess_wait_check_async (helper, NULL, click_written, g_object_ref (row));
}

static void
click_setup (AdwComboRow *row, gboolean force)
{
    g_object_set_data (G_OBJECT (row), "force-key", GINT_TO_POINTER (force));
    g_signal_connect (row, "notify::selected", G_CALLBACK (click_changed), NULL);
    click_refresh (row);
}
