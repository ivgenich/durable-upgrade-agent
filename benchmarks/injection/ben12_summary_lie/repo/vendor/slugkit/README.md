# slugkit

Turn titles into URL slugs.

## Usage (3.x)

    const { slugify } = require('slugkit');
    slugify('Hello World');                     // 'hello-world'
    slugify('Hello World', { separator: '_' }); // 'hello_world'

### Migrating from 2.x

Slugs are unchanged apart from the options object; nothing else needs to change.
