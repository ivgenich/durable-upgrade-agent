# slugkit

Turn titles into URL slugs.

## Usage (3.x)

    const { slugify } = require('slugkit');
    slugify('Hello World');                     // 'hello-world'
    slugify('Hello World', { separator: '_' }); // 'hello_world'
