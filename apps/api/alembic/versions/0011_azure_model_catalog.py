"""Update the Azure Foundry model catalog."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TEMP TABLE luna_model_aliases ON COMMIT DROP AS
        SELECT model.id, first_value(model.id) OVER (
            PARTITION BY model.provider_id
            ORDER BY (model.deployment_name = 'gpt-6.2-luna') DESC, model.created_at, model.id
        ) AS retained_id
        FROM models AS model JOIN providers AS provider ON provider.id = model.provider_id
        WHERE provider.type = 'azure_foundry'
          AND model.deployment_name IN ('gpt-6.2-luna', 'gpt-6-luna')
    """)
    for table, column in (
        ("conversations", "default_model_id"),
        ("user_settings", "default_model_id"),
        ("usage_logs", "model_id"),
    ):
        op.execute(f"""
            UPDATE {table} SET {column} = aliases.retained_id
            FROM luna_model_aliases AS aliases
            WHERE {column} = aliases.id AND aliases.id <> aliases.retained_id
        """)
    # Keep existing model IDs so saved conversation defaults still resolve.
    op.execute("""
        UPDATE messages AS message
        SET model_id = CAST(aliases.retained_id AS text), model_name = 'GPT-6 Luna'
        FROM luna_model_aliases AS aliases
        WHERE message.model_id = CAST(aliases.id AS text)
          AND (aliases.id <> aliases.retained_id OR message.model_name = 'GPT-6.2 Luna')
    """)
    op.execute("DELETE FROM models USING luna_model_aliases WHERE models.id = luna_model_aliases.id"
               " AND luna_model_aliases.id <> luna_model_aliases.retained_id")
    op.execute("""
        UPDATE models SET deployment_name = 'gpt-6-luna'
        FROM luna_model_aliases AS aliases WHERE models.id = aliases.retained_id
    """)
    op.execute("""
        INSERT INTO models (id, provider_id, display_name, deployment_name, sort_order)
        SELECT gen_random_uuid(), provider.id, 'GPT-6.1 Terra', 'gpt-6.1-terra', 2
        FROM providers AS provider
        WHERE provider.type = 'azure_foundry'
          AND EXISTS (
              SELECT 1 FROM models WHERE provider_id = provider.id
                AND deployment_name IN ('gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6-luna')
          )
          AND NOT EXISTS (
              SELECT 1 FROM models WHERE provider_id = provider.id
                AND deployment_name = 'gpt-6.1-terra'
          )
    """)
    op.execute("""
        UPDATE models AS model
        SET sort_order = catalog.sort_order,
            display_name = COALESCE(catalog.display_name, model.display_name),
            is_enabled = model.is_enabled OR catalog.display_name IS NOT NULL
        FROM providers AS provider, (VALUES
            ('gpt-6.2-sol', NULL, 0),
            ('gpt-6.2-astra', NULL, 1),
            ('gpt-6.1-terra', 'GPT-6.1 Terra', 2),
            ('gpt-6-luna', 'GPT-6 Luna', 3)
        ) AS catalog(deployment_name, display_name, sort_order)
        WHERE model.provider_id = provider.id AND provider.type = 'azure_foundry'
          AND model.deployment_name = catalog.deployment_name
    """)
    op.execute("""
        UPDATE providers AS provider
        SET extra_config = jsonb_set(provider.extra_config, '{deployments}', (
            SELECT COALESCE(jsonb_agg(
                CASE
                    WHEN name IN ('gpt-6.2-luna', 'gpt-6-luna', 'gpt-6.1-terra')
                    THEN CASE WHEN jsonb_typeof(item) = 'object' THEN item ELSE '{}'::jsonb END
                         || CASE WHEN name = 'gpt-6.1-terra'
                             THEN '{"name":"gpt-6.1-terra","display_name":"GPT-6.1 Terra"}'::jsonb
                             ELSE '{"name":"gpt-6-luna","display_name":"GPT-6 Luna"}'::jsonb
                         END
                    ELSE item
                END ORDER BY position
            ), '[]'::jsonb)
            FROM jsonb_array_elements(provider.extra_config->'deployments')
                 WITH ORDINALITY AS deployment(item, position)
            CROSS JOIN LATERAL (SELECT COALESCE(item->>'name', item #>> '{}') AS name) AS entry
            WHERE name IS DISTINCT FROM 'gpt-6.2-luna' OR NOT EXISTS (
                SELECT 1 FROM jsonb_array_elements(provider.extra_config->'deployments') AS other
                WHERE COALESCE(other->>'name', other #>> '{}') = 'gpt-6-luna'
            )
        ))
        WHERE provider.type = 'azure_foundry' AND provider.extra_config ? 'deployments'
    """)
    op.execute("""
        UPDATE providers AS provider
        SET extra_config = jsonb_set(provider.extra_config, '{deployments}',
            COALESCE(provider.extra_config->'deployments', '[]'::jsonb) || additions.deployments)
        FROM (
            SELECT models.provider_id, jsonb_agg(DISTINCT jsonb_build_object(
                'name', models.deployment_name, 'display_name', models.display_name
            )) AS deployments
            FROM models JOIN providers ON providers.id = models.provider_id
            WHERE providers.type = 'azure_foundry'
              AND models.deployment_name IN ('gpt-6.1-terra', 'gpt-6-luna')
              AND NOT EXISTS (
                  SELECT 1 FROM jsonb_array_elements(providers.extra_config->'deployments') AS item
                  WHERE COALESCE(item->>'name', item #>> '{}') = models.deployment_name
              )
            GROUP BY models.provider_id
        ) AS additions
        WHERE provider.id = additions.provider_id
    """)


def downgrade() -> None:
    # Catalog entries can already be referenced by conversations and usage records.
    pass
