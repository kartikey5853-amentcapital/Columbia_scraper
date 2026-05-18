HEADLESS = False
TOP_N_RESULTS = 20
RETAILER_TIMEOUT_MS = 45000

FILTERS = {
    "amazon": ["amazon.in"],
    "myntra": ["myntra.com"],
    "ajio": ["ajio.com"],
    "tatacliq": ["tatacliq.com"],
}

PLATFORM_RULES = {
    "amazon": {
        "price_selectors": [
            "span#priceblock_ourprice",
            "span#priceblock_dealprice",
            "span.a-price span.a-offscreen",
            "span.a-offscreen",
            ".a-price .a-price-whole",
        ],
        "title_selectors": [
            "span#productTitle",
            "h1#title",
            "h1 span",
            ".product-title-word-break",
        ],
        "image_selectors": [
            "img#landingImage",
            "img#imgBlkFront",
            "#main-image-container img",
            "img.a-dynamic-image",
            "img",
        ],
    },
    "myntra": {
        "price_selectors": [
            "span.pdp-price",
            "h1.pdp-price strong",
            ".pdp-price",
            ".pdp-discount-container .pdp-price",
        ],
        "title_selectors": [
            "h1.pdp-title",
            "h1.pdp-name",
            "h1",
        ],
        "image_selectors": [
            ".image-grid-image",
            ".pdp-image img",
            "img",
        ],
    },
    "ajio": {
        "price_selectors": [
            "div.prod-sp",
            ".prod-sp",
            ".prod-price-section .prod-sp",
            ".price",
            "[class*='price']",
            "[class*='Price']",
        ],
        "title_selectors": [
            "h1.prod-name",
            "h1.prod-title",
            ".prod-name",
            "h1",
        ],
        "image_selectors": [
            ".rilrtl-lazy-img",
            ".prod-image img",
            ".img-alignment img",
            "img",
        ],
    },
    "tatacliq": {
        "price_selectors": [
            "div.ProductDetailsMainCard__productPrice",
            "span.pdp-offer-price",
            "[class*='productPrice']",
            "[class*='ProductPrice']",
            "[class*='price']",
            "[class*='Price']",
        ],
        "title_selectors": [
            "h1.ProductDetailsMainCard__productName",
            "h1.pdp-title",
            "[class*='productName']",
            "[class*='ProductName']",
            "h1",
        ],
        "image_selectors": [
            "[class*='ProductImage'] img",
            "[class*='productImage'] img",
            "[class*='image'] img",
            "[class*='Image'] img",
            "img",
        ],
    },
}