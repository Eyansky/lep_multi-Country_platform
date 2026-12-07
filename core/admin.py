from django.contrib import admin, messages

# templates/admin/base_site.html links the admin header to the dashboard,
# which replaces Django's generic "View site" link.
admin.site.site_url = None


def apply_to_selected(
    modeladmin, request, queryset, operation, *, refusals, done_message, skipped_message
):
    """Run a domain operation once per selected row and report the outcome.

    Each call is its own transaction, so one refused row does not undo the
    others. done_message and skipped_message turn a count into the message.
    """
    done = skipped = 0
    for pk in queryset.values_list("pk", flat=True):
        try:
            operation(pk)
        except refusals:
            skipped += 1
        else:
            done += 1
    if done:
        modeladmin.message_user(request, done_message(done), messages.SUCCESS)
    if skipped:
        modeladmin.message_user(request, skipped_message(skipped), messages.WARNING)
