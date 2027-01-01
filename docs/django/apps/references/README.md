# references

`isik.django.apps.references` (`isik[richtext]`) - which rows' rich text names which rows, kept as each is saved, and
what naming one does: a reference's actions, and what deleting a row a text names does. The references themselves -
kinds, the node, the field option - are [rich text's](../common/db/richtext.md#references); this app keeps their
uses.

```python
INSTALLED_APPS = [..., "django.contrib.contenttypes", "isik.django.apps.references"]
```

## Uses

Each save of a row whose `RichTextField(references=...)` names rows writes its `ReferenceUse` rows - `holder_label`
(the row's concrete model, as its lower-case `app_label.model`), `holder_id`, `field`, `kind`, `target_id`,
`named_by_id`. Each is a plain column - no key to `ContentType` or the user model - so the uses may live in another
schema than the rows they're of:

- a row the text names anew gets a use, `named_by_id` the primary key of the user saving it (see `acting()`), none for
  nobody signed in;
- one it no longer names is marked `removed_at`, and kept - with whether its actions ran;
- one named again has the mark cleared.

A row's uses go with it - its delete, a cascade's included. `uses_of(target)` - a queryset of the uses naming a row
that their texts still name; `uses_in(row, field_name=None)` - a row's, removed ones too. `holders_of(uses)` - `[(use,
row)]`, one query for each model holding them, leaving out rows that are gone and models no longer installed - read
where the code is; who may see one stays the project's. `label_of(model_or_row)` - the `holder_label` of a model's
uses, or a row's; `model_of(label)` - the model one names, None for one no longer installed.

The use model is swappable: subclass `AbstractReferenceUse` - `class Meta(AbstractReferenceUse.Meta)` brings its
constraint, and each concrete model gets its `(kind, target_id)` index - and name it in
`ISIK['DJANGO']['REFERENCES']['USE_MODEL']`. `ISIK['DJANGO']['REFERENCES']['USE_FIELDS']` - `f(row) -> {field:
value}`, or its dotted path - gives the project's own fields of each use `row`'s text writes: set on a use it adds,
and on each it marks removed or named again - a partition, a tenant.

## Actions

```python
@referenceable("person", label=_("Person"))
class PersonReference(Reference):
    viewset = UserViewSet
    shows = {"name": lambda person: person.get_full_name()}
    when = Moment.SAVE

    def when_referenced(self, person, by):
        notify(person, "mentioned", by.row, by.user)
```

`when_referenced(target, by)` runs once a row's text names `target` and the reference's `when` says it's time -
`Moment.SAVE`, as it's saved; `Moment.SNAPSHOT`, once its field has frozen (`snapshot_when`); a function of the row; or,
unset, the field's snapshot where it has one, else each save. `when_no_longer_referenced(target, by)` runs once the
text stops naming a target whose first action ran - never because the target was deleted. `by` is `By(row, field,
user)`. The signals `referenced` and `no_longer_referenced` go out beside them, `sender` the `Reference` class.

Each runs after the save commits, claiming its use in the transaction it runs in - "referenced" while the use is named,
"no longer" while it's removed - so it runs once however often the row is saved or the hook is retried, and not for a
state already over. Without `act_again`, each runs once for a row, a field and a target, ever; with it, naming one anew
runs both again. A failing action rolls its claim back and is logged; the others still run, and
`reference_use_drift(repair=True)` runs it again. A target gone runs nothing.

`acting(user)` - a context manager - says whose saves happen inside it. `RichTextModelSerializerMixin.save()` saves
inside `acting(request.user)`; the admin and scripts wrap their own saves where an action needs to know who.

## Deleting what's named

A reference's `on_delete` says what deleting a row of its kind does while a text names it - a cascade's and a
queryset's deletes included:

- `OnDelete.KEEP` (the default) - nothing; the text keeps its last known text.
- `OnDelete.REFUSE` - `ProtectedError`, naming the uses.
- a function of the target and its uses (a queryset).

Each is asked once the delete's own rows are gone, so a text deleted with its target - a document's own text naming
it - doesn't count. A refusal is raised inside the delete's transaction: to carry on after one, delete inside
`transaction.atomic()` of your own.

## Drift

A queryset's `update()`, and SQL of a project's own, write no uses. `reference_use_drift(repair=False, limit=None)`
says, one sentence each, where a row's uses aren't what its text names, where the uses of a row that's gone are still
there, and where an action is due and hasn't run; `repair=True` sets each right as it's found, running the actions with
`by.user` None. `limit` stops after that many - a scheduled task repairs in batches. `holders` - models, or querysets
of their rows - are the rows it walks, every followed model's unless given; `uses` - a queryset - the uses it compares
with them and calls gone, every use unless given. Give the uses of the rows walked: a repair rewrites a walked row's
uses it wasn't given. A row a use names that's outside the rows walked, and still there, isn't gone. Each row's
targets are read in its where - see rich text's `REFERENCES_WHERE`:

```python
reference_use_drift(repair=True, holders=[Announcement], uses=ReferenceUse.objects.all())
```
