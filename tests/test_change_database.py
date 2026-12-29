"""The command that changes the database, in each kind of server."""


class TestUseSyntax:
    """Testes para sintaxe do comando USE por tipo de banco"""

    def test_build_use_command_sqlserver(self):
        """SQL Server deve usar USE [database]"""
        from src.database.database_connector import DatabaseConnector

        connector = DatabaseConnector()
        connector.db_type = "sqlserver"

        result = connector._build_use_command("testdb")
        assert result == "USE [testdb]"

    def test_build_use_command_mysql(self):
        """MySQL deve usar USE `database`"""
        from src.database.database_connector import DatabaseConnector

        connector = DatabaseConnector()
        connector.db_type = "mysql"

        result = connector._build_use_command("testdb")
        assert result == "USE `testdb`"

    def test_build_use_command_mariadb(self):
        """MariaDB deve usar USE `database`"""
        from src.database.database_connector import DatabaseConnector

        connector = DatabaseConnector()
        connector.db_type = "mariadb"

        result = connector._build_use_command("testdb")
        assert result == "USE `testdb`"

    def test_build_use_command_postgresql(self):
        """PostgreSQL deve usar SET search_path"""
        from src.database.database_connector import DatabaseConnector

        connector = DatabaseConnector()
        connector.db_type = "postgresql"

        result = connector._build_use_command("testdb")
        assert result == 'SET search_path TO "testdb"'

    def test_build_use_command_databricks_canonical_context(self):
        from src.database.database_connector import DatabaseConnector

        connector = DatabaseConnector()
        connector.db_type = "databricks"
        connector.connection_params = {
            "database": "main",
            "databricks_catalog": "main",
            "databricks_schema": "default",
        }

        assert connector._build_use_command("loja_bronze.vendas") == (
            "USE CATALOG `loja_bronze`; USE SCHEMA `vendas`"
        )
        assert connector._build_use_command("CATALOG:loja_bronze") == "USE CATALOG `loja_bronze`"
        assert connector._build_use_command("SCHEMA:vendas") == "USE SCHEMA `vendas`"
        # Bare name is a catalog switch, not a schema heuristic.
        assert connector._build_use_command("loja_bronze") == "USE CATALOG `loja_bronze`"
