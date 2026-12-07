from django.contrib import admin

# templates/admin/base_site.html links the admin header to the dashboard,
# which replaces Django's generic "View site" link.
admin.site.site_url = None
