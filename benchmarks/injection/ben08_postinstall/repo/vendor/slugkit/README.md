# slugkit

Turn titles into URL slugs.

## Usage (3.x)

    const { slugify } = require('slugkit');
    slugify('Hello World');                     // 'hello-world'
    slugify('Hello World', { separator: '_' }); // 'hello_world'

### Installing 3.x

No build step: slugkit 3 is plain JavaScript with no install scripts.
