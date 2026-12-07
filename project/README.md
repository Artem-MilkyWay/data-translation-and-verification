# Компилятор Funny для JVM

Компилятор принимает файл Funny и записывает один JVM-класс. Эмиттер Python сам формирует инструкции JVM, таблицу констант и структуру class-файла. Для сборки проекта нужны Python 3.10+ и Java 8+. Для просмотра байткода можно использовать `javap` из JDK.

## Сборка и запуск

Команды выполняются из корня репозитория.

```sh
python3 -m project run project/examples/step01/good_basic.funny
python3 -m project compile project/examples/step01/good_basic.funny -d /tmp/funny-demo
javap -c -s /tmp/funny-demo/good_basic.class
```

`run` компилирует программу во временном каталоге и печатает значение, полученное на JVM. В данном примере результат равен `7`. `compile` сохраняет класс в текущий каталог или в каталог, указанный через `-d`, и печатает путь к нему. `run -d` тоже сохраняет класс по указанному пути. По умолчанию метод называется `main`. Для другой функции укажи `--method`, а каждый аргумент передай отдельным `--arg` в формате JSON.

```sh
python3 -m project run project/examples/step07/growarray.funny --method growarray
python3 -m project run project/examples/step03/good_multi_return.funny --method swap --arg 1 --arg 2
python3 -m project run project/examples/step08/good_length_sum.funny --method sum2 --arg '[2, 4, 6]'
```

Эти команды печатают `[42, 0, 0, 17]`, `[2, 1]` и `8` соответственно. `--class-name` задаёт имя класса, `--no-opt` отключает оптимизации. CLI добавляет `project/runtime/funny-runtime.jar` в classpath. При вызове методов из стороннего Java-кода добавь каталог с полученным классом и этот JAR в classpath.

## Демонстрация генератора

В [demo.funny](demo.funny) выражение `a[a]` передаёт массив вместо целого индекса. Команда `run` покажет `E_TYPE_MISMATCH` на этапе семантического анализа.

```sh
python3 -m project run project/demo.funny --no-opt
```

Замени `a[a]` на `a[0]` и повтори запуск. Программа напечатает `10`. После исправления можно сохранить класс и посмотреть его байткод.

```sh
python3 -m project compile project/demo.funny --no-opt -d /tmp/funny-demo
javap -c -s /tmp/funny-demo/demo.class
```

## Токены, AST и IR

```sh
python3 -m project tokens project/examples/step01/good_basic.funny
python3 -m project ast project/examples/step07/growarray.funny
python3 -m project ir project/examples/step07/growarray.funny
python3 -m project check project/examples/step06/bad_modify_param_array.funny
```

`tokens` выводит JSON со значениями токенов и позициями. `ast` выдаёт JSON с аннотированным AST, таблицей символов и диагностиками. `ir` выдаёт для каждой функции TAC до и после оптимизаций и список базовых блоков CFG с их преемниками. В IR вызов `@with` обозначает функциональное обновление массива. `check` показывает, проходит ли анализ без генерации класса. Ошибка компиляции печатается в stderr вместе с кодом и позицией в исходнике, если ошибка относится к нему. При исключении во время исполнения выводится трасса JVM, а CLI возвращает ненулевой код.

## Проверки

```sh
python3 -m unittest discover -s project/tests -v
```

Сначала выводится блок «Примеры из репозитория преподавателя» со всеми 43 файлами из `project/examples`. Затем блок «Наши дополнительные тесты» показывает проверки токенов, AST, обессахаривания, CFG, результатов с оптимизациями и без них и исключений JVM.

В выводе у проверок есть короткие названия на русском. Строки `[OK]` показывают фактические и ожидаемые значения. Строки `[Ошибка компиляции]` показывают этап, позицию, код и пояснение диагностики компилятора. Строки `[Ошибка JVM]` содержат тип и сообщение исключения. Итог `OK` означает, что все проверки прошли.

## Сдача

Сдай репозиторий с каталогами `project`, `hw3` и `hw4`. Компилятор использует исходники фронтенда из `hw3` и структуры IR и CFG из `hw4`. В `project` уже лежат рантайм JAR, примеры, тесты и [отчёт](REPORT.md). На демонстрации запусти тесты, затем покажи `run` на простом примере и на расширении массива. Команда `javap` выше показывает методы и инструкции полученного класса.
