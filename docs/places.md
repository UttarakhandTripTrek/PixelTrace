# Your places list

PixelTrace suggests a place for each photo from the words in file names, website text and pages. It only knows the places in your list, so a list for your own photos makes it useful: towns, routes, venues, shops, events.

```yaml
# pixeltrace.yaml
places: my-places.yaml
```

```yaml
# my-places.yaml
places:
  - id: old-town                 # any unique id. It is saved with your approvals, so keep it
    name: Old Town
    type: main                   # a main place. You choose one of these for a photo
    aliases: [Altstadt, Old City]   # other spellings, also wrong ones that your website uses
  - id: town-hall
    name: Town Hall
    type: building               # any other word: something inside a main place, or something in the picture
    parent: old-town             # a photo of the Town Hall belongs to Old Town
    coordinates: {latitude: 48.137, longitude: 11.575, radius_m: 200}   # optional, for photos with GPS
```

- **Main places** (`type: main`) are the choices on the Confirm details page. Older lists use `type: trek`, which means the same.
- **Every other type** is a detail. A detail with a `parent` also points to its main place.
- Without a list, everything else still works, and you confirm photos without a place.

Save the file while PixelTrace runs, and it reads the photos' clues again. [places/himalaya.yaml](../places/himalaya.yaml) is a full example for treks in the Indian Himalaya.
