from django.db import migrations


class PostgreSQLRunSQL(migrations.RunSQL):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            super().database_backwards(app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):
    dependencies = [("records", "0001_initial")]

    operations = [
        PostgreSQLRunSQL(
            sql=[
                """
                ALTER TABLE records_beneficiaryrecord
                ADD CONSTRAINT rec_district_country_fk
                FOREIGN KEY (district_id, country_id)
                REFERENCES records_district (id, country_id) NOT DEFERRABLE
                """,
                """
                ALTER TABLE records_beneficiaryrecord
                ADD CONSTRAINT rec_program_country_fk
                FOREIGN KEY (program_id, country_id)
                REFERENCES records_program (id, country_id) NOT DEFERRABLE
                """,
            ],
            reverse_sql=[
                "ALTER TABLE records_beneficiaryrecord DROP CONSTRAINT rec_program_country_fk",
                "ALTER TABLE records_beneficiaryrecord DROP CONSTRAINT rec_district_country_fk",
            ],
        )
    ]
