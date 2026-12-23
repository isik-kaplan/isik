"""
A person's data, exported for them: a zip of one JSON file per topic, the files they uploaded, and an HTML page they
can read - asked for by the person, or by staff for them, and always theirs alone to download.

Register what each model holds of a person (`registry.exported()`), name the project's export model and the rest in
`ISIK['DJANGO']['EXPORTS']` (`conf`), then:

    export = request_export(request.user)               # queued; built by the task isik.exports.build
    may_download(request.user, export)                  # what views.download() asks
    sweep_exports()                                     # from the beat - expires old zips, fails stuck builds

`signals.export_ready` and `signals.export_failed` are the project's to tell the person - by mail to their own
address, a link to its `views.download` - and what a zip holds is the BACKEND's: `backends.Zip`, or a subclass of it.
"""
