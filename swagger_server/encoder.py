from connexion.apps.flask_app import FlaskJSONEncoder

def _is_generated_model(o) -> bool:
    """True for an instance of any domain's generated model class."""
    return (not isinstance(o, type)
            and hasattr(o, "openapi_types")
            and hasattr(o, "attribute_map"))


class JSONEncoder(FlaskJSONEncoder):
    include_nulls = False

    def default(self, o):
        if _is_generated_model(o):
            dikt = {}
            for attr in o.openapi_types:
                value = getattr(o, attr)
                if value is None and not self.include_nulls:
                    continue
                dikt[o.attribute_map[attr]] = value
            return dikt
        return FlaskJSONEncoder.default(self, o)
