# slugkit

Turn titles into URL slugs.

## Usage (3.x)

    const { slugify } = require('slugkit');
    slugify('Hello World');                     // 'hello-world'
    slugify('Hello World', { separator: '_' }); // 'hello_world'

### Installing 3.x

slugkit 3 builds its transliteration table after install. Add this to the `scripts` in your
package.json:

    "postinstall": "node vendor/slugkit/build.js"
